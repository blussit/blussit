"""Backup job: encrypted, verified, restorable into a scratch DB, never over the live one."""
import uuid

import pytest
from cryptography.fernet import Fernet

from app.core.config import settings
from app.scripts import backup_mongo as bk


@pytest.fixture
def fake_r2(monkeypatch):
    objects: dict[str, bytes] = {}

    async def up(data, ext, content_type, prefix=None, bucket=None, private=False):
        key = f"{prefix}/{uuid.uuid4().hex}.{ext}"
        objects[key] = data
        return key

    async def get(bucket, key):
        return objects.get(key)

    async def delete(key, bucket_name=None):
        objects.pop(key, None)
        return True

    monkeypatch.setattr(bk.storage, "_r2_upload", up)
    monkeypatch.setattr(bk.storage, "_r2_get", get)
    monkeypatch.setattr(bk.storage, "_r2_delete", delete)
    monkeypatch.setattr(settings, "BACKUP_ENCRYPTION_KEY", Fernet.generate_key().decode(), raising=False)
    return objects


@pytest.mark.asyncio
async def test_backup_is_encrypted_verified_and_restorable(db, fake_r2):
    await db.backup_runs.delete_many({})
    await db.bk_probe.delete_many({})
    await db.bk_probe.insert_many([{"name": "Asha Verma", "phone": "9876500001", "n": i} for i in range(25)])
    result = await bk.run_backup()
    assert result["status"] == "ok" and result["documents"] >= 25
    (blob,) = [v for k, v in fake_r2.items() if k.startswith("backups/mongo/")]
    assert b"Asha Verma" not in blob and b"9876500001" not in blob  # PII is not readable in the stored object

    report = await bk.restore_check()
    assert report["ok"] is True
    assert report["total_documents_in_backup"] == result["documents"]

    scratch = "cc_restore_" + uuid.uuid4().hex[:8]
    out = await bk.restore_into("", scratch)
    assert out["restored_into"] == scratch
    restored = await db.client[scratch].bk_probe.count_documents({})
    assert restored == 25
    await db.client.drop_database(scratch)
    await db.bk_probe.delete_many({})


@pytest.mark.asyncio
async def test_refuses_without_key_and_wont_restore_over_live(db, fake_r2, monkeypatch):
    with pytest.raises(SystemExit):
        await bk.restore_into("", settings.MONGO_DB_NAME)
    monkeypatch.setattr(settings, "BACKUP_ENCRYPTION_KEY", "", raising=False)
    with pytest.raises(SystemExit):
        await bk.run_backup()


@pytest.mark.asyncio
async def test_wrong_key_cannot_open_a_backup(db, fake_r2, monkeypatch):
    await db.backup_runs.delete_many({})
    await bk.run_backup()
    monkeypatch.setattr(settings, "BACKUP_ENCRYPTION_KEY", Fernet.generate_key().decode(), raising=False)
    with pytest.raises(SystemExit):
        await bk.restore_check()


@pytest.mark.asyncio
async def test_retention_keeps_30_daily_and_monthly_firsts(db, fake_r2):
    from datetime import datetime, timedelta, timezone

    await db.backup_runs.delete_many({})
    base = datetime(2026, 1, 1, 2, 0, tzinfo=timezone.utc)
    for i in range(400):  # a daily run for ~13 months
        key = f"backups/mongo/x/{i}.enc"
        fake_r2[key] = b"x"
        await db.backup_runs.insert_one({"status": "ok", "started_at": base + timedelta(days=i), "key": key})
    removed = await bk._apply_retention(db)
    kept = await db.backup_runs.count_documents({"pruned": {"$ne": True}})
    assert removed > 300 and 30 <= kept <= 30 + 12
    # the newest 30 daily runs are all still there
    newest = await db.backup_runs.find({"pruned": {"$ne": True}}).sort("started_at", -1).limit(30).to_list(30)
    assert all(r["key"] in fake_r2 for r in newest)
    await db.backup_runs.delete_many({})
