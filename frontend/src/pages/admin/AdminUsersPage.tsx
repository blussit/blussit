import { Filters } from "../../components/shared/Filters";
import { useDebouncedValue } from "../../components/shared/ListControls";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { KeyRound, Pencil, Plus, RotateCcw, Trash2, UserX, UserRound } from "lucide-react";
import { adminUserApi, adminServiceCenterApi } from "../../api/admin";
import { payrollApi } from "../../api/payroll";
import { PayFields, emptyPayDraft, payDraftError, payDraftToPayload, type PayDraft } from "../../components/payroll/PayFields";
import { useDefaultCaptainPay } from "../../components/payroll/useDefaultCaptainPay";
import { Button, DataTable, ErrorState, Input, Modal, Select, StatusBadge } from "../../components/ui";
import { CustomerDetailDrawer } from "../../components/shared/CustomerDetailDrawer";
import { StaffResetPasswordDialog } from "../../components/shared/StaffResetPasswordDialog";
import { ManagerAlertsToggle } from "../../components/manager/WhatsAppAlertsSwitch";
import { CenterScopePicker, SupervisorPermissionsEditor, emptySupervisorPermissions } from "../../components/admin/SupervisorPermissionsEditor";
import { useConfirm } from "../../context/ConfirmContext";
import { useToast } from "../../context/ToastContext";
import { useAuth } from "../../context/AuthContext";
import { getErrorMessage } from "../../lib/api-client";
import { cleanMobileInput, validateIndianMobile } from "../../lib/validators";
import type { SupervisorPermissions, User, UserRole } from "../../types";
import { centerLabel } from "../../lib/centerLabel";

/** A pasted "+91 98765 43210" should still find the stored 10-digit number. */
function normaliseSearch(raw: string): string {
  const text = raw.trim();
  if (!/^[+\d][\d\s+-]*$/.test(text)) return text;
  let digits = text.replace(/\D/g, "");
  if (digits.length === 12 && digits.startsWith("91")) digits = digits.slice(2);
  return digits;
}

const emptyForm = { full_name: "", email: "", phone: "", password: "", role: "captain" as UserRole, service_center_id: "" };

export default function AdminUsersPage() {
  const queryClient = useQueryClient();
  const confirm = useConfirm();
  const { push: pushToast } = useToast();
  const { user: me } = useAuth();
  const [role, setRole] = useState("");
  const [search, setSearch] = useState("");
  const [debounced, setDebounced] = useState("");
  const [page, setPage] = useState(1);
  // Where the customer lives (home center / city / pincode) — filter + sort.
  const [centerFilter, setCenterFilter] = useState("");
  const [cityFilter, setCityFilter] = useState("");
  const [pincodeFilter, setPincodeFilter] = useState("");
  const debouncedPincode = useDebouncedValue(pincodeFilter, 300);
  const [sortKey, setSortKey] = useState("created_at");
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState(emptyForm);
  // Captains are created with how they are paid (salary / commission), a deposit and a kit.
  const [pay, setPay] = useState<PayDraft>(() => emptyPayDraft());
  const [payPrefilled, setPayPrefilled] = useState(false);
  const [permissions, setPermissions] = useState<SupervisorPermissions>(() => emptySupervisorPermissions());
  const [centerScope, setCenterScope] = useState<string[] | null>(null);
  const [error, setError] = useState("");
  // Editing an EXISTING account — most often to link/relink a manager's
  // service center. adminUserApi.update (PUT /users/:id) already existed
  // and already supported this field; it just had no UI to reach it, which
  // is how a manager account with no center could exist with no way to fix
  // it short of a raw API call — a real incident this closes.
  const [editUser, setEditUser] = useState<User | null>(null);
  const [editForm, setEditForm] = useState({ full_name: "", role: "captain" as UserRole, service_center_id: "", phone: "" });
  const [editPermissions, setEditPermissions] = useState<SupervisorPermissions>(() => emptySupervisorPermissions());
  const [editCenterScope, setEditCenterScope] = useState<string[] | null>(null);
  const [editError, setEditError] = useState("");
  // A customer's name opens their full purchase history (bookings + plans);
  // get_customer_360 is customer-only, so staff rows don't get this.
  const [detailCustomerId, setDetailCustomerId] = useState<string | null>(null);
  const [resetFor, setResetFor] = useState<User | null>(null);

  // Search runs on the server (name / phone / email across every page), a
  // beat after the last keystroke so typing never fires a request per letter.
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebounced(normaliseSearch(search));
      setPage(1);
    }, 300);
    return () => window.clearTimeout(timer);
  }, [search]);

  const { data, isLoading, isFetching, error: usersError, refetch: refetchUsers } = useQuery({
    queryKey: ["admin-users", role, debounced, page, centerFilter, cityFilter, debouncedPincode, sortKey],
    queryFn: () =>
      adminUserApi.list({
        role: role || undefined, search: debounced || undefined, page, page_size: 15,
        center_id: centerFilter || undefined, city: cityFilter || undefined, pincode: debouncedPincode.trim() || undefined,
        sort_by: sortKey, sort_order: sortKey === "created_at" || sortKey === "bookings_count" || sortKey === "last_booking_at" ? -1 : 1,
      }),
    placeholderData: keepPreviousData, // the old rows stay put while the new ones load — no flash
  });

  const facetsQuery = useQuery({ queryKey: ["admin-user-location-facets"], queryFn: () => adminUserApi.locationFacets(), staleTime: 60_000 });
  // Pickers for NEW work (assign a center) offer active centers only; the list
  // filter also shows paused / archived ones (their staff and history stay).
  const centersQuery = useQuery({ queryKey: ["admin-centers-lite"], queryFn: () => adminServiceCenterApi.list({ page: 1, page_size: 100, active_only: true }) });
  const { data: historyCenters } = useQuery({ queryKey: ["admin-centers-history"], queryFn: () => adminServiceCenterApi.list({ page: 1, page_size: 100, include_archived: true }) });
  const centers = centersQuery.data;
  // A failed centers read would leave the picker on "Not Assigned" only —
  // which reads as "this person has no center". Say it failed instead.
  const centersError =
    centersQuery.isError && !centers ? (
      <ErrorState message="Couldn't load service centers." onRetry={() => void centersQuery.refetch()} busy={centersQuery.isFetching} className="p-4" />
    ) : null;

  // The picked center's suggested captain pay — a prefill, never forced.
  const { defaultPay } = useDefaultCaptainPay(form.service_center_id, open && form.role === "captain");
  useEffect(() => {
    if (!open || form.role !== "captain" || payPrefilled || !defaultPay) return;
    setPay(emptyPayDraft(defaultPay));
    setPayPrefilled(true);
  }, [open, form.role, payPrefilled, defaultPay]);

  const createStaffMutation = useMutation({
    // Blank optional fields go as "absent", never "" — an empty email was a
    // 422 ("not a valid email address"), so a phone-only captain could
    // never be created from here.
    mutationFn: () => {
      const common = {
        full_name: form.full_name.trim(),
        password: form.password,
        email: form.email.trim().toLowerCase() || undefined,
        phone: form.phone || undefined,
        service_center_id: form.service_center_id || undefined,
      };
      return form.role === "captain"
        ? payrollApi.createCaptain({ ...common, pay: payDraftToPayload(pay) })
        : adminUserApi.createStaff({
            ...common,
            role: form.role,
            ...(form.role === "supervisor" ? { permissions, center_scope: centerScope ?? undefined } : {}),
          });
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["admin-users"] });
      queryClient.invalidateQueries({ queryKey: ["payroll-captains"] });
      setOpen(false);
      setForm(emptyForm);
      setPay(emptyPayDraft());
      setPayPrefilled(false);
      setPermissions(emptySupervisorPermissions());
      setCenterScope(null);
      pushToast({ tone: "success", title: "Staff account created" });
    },
    onError: (err) => setError(getErrorMessage(err)),
  });

  // Every row action reports back — a refused suspend/delete (the only
  // admin, an account with live bookings) used to fail in total silence.
  const rowError = (err: unknown) => pushToast({ tone: "error", title: getErrorMessage(err) });
  const suspendMutation = useMutation({
    mutationFn: adminUserApi.suspend,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["admin-users"] });
      pushToast({ tone: "success", title: "Account suspended — signed out everywhere" });
    },
    onError: rowError,
  });

  const reactivateMutation = useMutation({
    mutationFn: (id: string) => adminUserApi.update(id, { status: "active" }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["admin-users"] });
      pushToast({ tone: "success", title: "Account reactivated" });
    },
    onError: rowError,
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => adminUserApi.remove(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["admin-users"] });
      pushToast({ tone: "success", title: "Account deleted" });
    },
    onError: rowError,
  });

  const updateMutation = useMutation({
    mutationFn: () => {
      const { phone, ...rest } = editForm;
      // Phone goes only when it actually changed — the backend then marks
      // it unverified and blocks duplicates / our own WhatsApp number.
      const phoneChanged = phone !== (editUser!.phone || "");
      return adminUserApi.update(editUser!.id, {
        ...rest,
        service_center_id: editForm.service_center_id || null,
        ...(phoneChanged ? { phone } : {}),
        ...(editForm.role === "supervisor" ? { permissions: editPermissions, center_scope: editCenterScope } : {}),
      });
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["admin-users"] });
      setEditUser(null);
      pushToast({ tone: "success", title: "Account updated" });
    },
    onError: (err) => setEditError(getErrorMessage(err)),
  });

  const openEdit = (u: User) => {
    setEditError("");
    setEditForm({ full_name: u.full_name, role: u.role, service_center_id: u.service_center_id || "", phone: u.phone || "" });
    setEditPermissions(u.permissions || emptySupervisorPermissions());
    setEditCenterScope(u.center_scope ?? null);
    setEditUser(u);
  };

  // Icons in the wide table, icon and word on a phone card. A captain's pay, password and suspension live on their
  // profile (Captains), so here they get one link to it.
  const word = (text: string) => <span className="md:hidden">{text}</span>;
  const userActions = (u: User) => (
    <div className="flex flex-wrap justify-end gap-2 md:flex-nowrap" onClick={(e) => e.stopPropagation()}>
      <Button size="sm" variant="outline" aria-label={`Edit ${u.full_name}`} title="Edit" onClick={() => openEdit(u)}>
        <Pencil className="h-3.5 w-3.5" /> {word("Edit")}
      </Button>
      {u.role === "captain" ? (
        <Link
          to={`/admin/captains?captain=${u.id}`}
          aria-label={`Open ${u.full_name}'s captain profile`}
          title="Captain Profile"
          className="inline-flex items-center justify-center gap-1.5 rounded-full border border-gray-300 bg-white px-3 py-1.5 text-sm font-medium text-[var(--color-text-primary)] hover:border-[var(--color-primary)] hover:text-[var(--color-primary)]"
        >
          <UserRound className="h-3.5 w-3.5" /> {word("Profile")}
        </Link>
      ) : (
        <>
          {u.role !== "customer" && u.id !== me?.id && (
            <Button size="sm" variant="outline" aria-label={`Reset ${u.full_name}'s password`} title="Reset Password" onClick={() => setResetFor(u)}>
              <KeyRound className="h-3.5 w-3.5" /> {word("Password")}
            </Button>
          )}
          {u.id === me?.id ? null : u.status !== "suspended" ? (
            <Button
              size="sm"
              variant="outline"
              aria-label={`Suspend ${u.full_name}`}
              title="Suspend"
              isLoading={suspendMutation.isPending && suspendMutation.variables === u.id}
              onClick={async () => {
                if (
                  await confirm({
                    title: `Suspend ${u.full_name}?`,
                    message: "They're signed out on every device and can't log in until reactivated.",
                    tone: "danger",
                    confirmLabel: "Suspend",
                  })
                )
                  suspendMutation.mutate(u.id);
              }}
            >
              <UserX className="h-3.5 w-3.5" /> {word("Suspend")}
            </Button>
          ) : (
            <Button
              size="sm"
              variant="outline"
              aria-label={`Reactivate ${u.full_name}`}
              title="Reactivate"
              isLoading={reactivateMutation.isPending && reactivateMutation.variables === u.id}
              onClick={() => reactivateMutation.mutate(u.id)}
            >
              <RotateCcw className="h-3.5 w-3.5" /> {word("Reactivate")}
            </Button>
          )}
        </>
      )}
      {u.id !== me?.id && (
        <Button
          size="sm"
          variant="ghost"
          aria-label={`Delete ${u.full_name}`}
          title="Delete Account"
          isLoading={deleteMutation.isPending && deleteMutation.variables === u.id}
          onClick={async () => {
            if (await confirm({ title: `Delete ${u.full_name}?`, message: "This cannot be undone.", tone: "danger", confirmLabel: "Delete" }))
              deleteMutation.mutate(u.id);
          }}
        >
          <Trash2 className="h-3.5 w-3.5 text-[var(--color-error)]" />
        </Button>
      )}
    </div>
  );

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-[var(--color-text-primary)]">Users</h1>
          <p className="mt-1 text-sm text-[var(--color-text-secondary)]">Manage customers, captains, and managers.</p>
        </div>
        <Button
          onClick={() => {
            setError("");
            setForm(emptyForm);
            setPay(emptyPayDraft());
            setPayPrefilled(false);
            setOpen(true);
          }}
        >
          <Plus className="h-4 w-4" /> Add Staff Account
        </Button>
      </div>

      <Filters
        search={search}
        onSearch={setSearch}
        placeholder="Name, phone or email"
        active={[role, centerFilter, cityFilter, pincodeFilter].filter(Boolean).length + (sortKey !== "created_at" ? 1 : 0)}
        onClear={() => { setRole(""); setCenterFilter(""); setCityFilter(""); setPincodeFilter(""); setSortKey("created_at"); setPage(1); }}
      >
        <Select label="Role" value={role} onChange={(e) => { setRole(e.target.value); setPage(1); }}>
          <option value="">All Roles</option>
          <option value="customer">Customer</option>
          <option value="captain">Captain</option>
          <option value="manager">Manager</option>
          <option value="supervisor">Supervisor</option>
          <option value="admin">Admin</option>
        </Select>
        <Select label="Center" value={centerFilter} onChange={(e) => { setCenterFilter(e.target.value); setPage(1); }}>
          <option value="">All Centers</option>
          {(historyCenters?.data || []).map((c) => <option key={c.id} value={c.id}>{centerLabel(c)}</option>)}
        </Select>
        <Select label="City" value={cityFilter} onChange={(e) => { setCityFilter(e.target.value); setPage(1); }}>
          <option value="">All Cities</option>
          {(facetsQuery.data?.cities || []).map((c) => <option key={c} value={c}>{c}</option>)}
        </Select>
        <Input label="Pincode" inputMode="numeric" maxLength={6} placeholder="452001" value={pincodeFilter} onChange={(e) => { setPincodeFilter(e.target.value.replace(/\D/g, "")); setPage(1); }} />
        <Select label="Sort By" value={sortKey} onChange={(e) => { setSortKey(e.target.value); setPage(1); }}>
          <option value="created_at">Newest</option>
          <option value="full_name">Name</option>
          <option value="center">Center</option>
          <option value="city">City</option>
          <option value="pincode">Pincode</option>
          <option value="bookings_count">Most Bookings</option>
          <option value="last_booking_at">Last Booking</option>
        </Select>
      </Filters>
        {data && (
          <p className={`-mt-3 text-sm text-[var(--color-text-secondary)] transition-opacity ${isFetching ? "opacity-50" : ""}`}>
            {data.meta.total} {data.meta.total === 1 ? "User" : "Users"}
            {debounced ? ` Matching “${search.trim()}”` : ""}
          </p>
        )}

      <DataTable<User>
        mobileCard={(u) => (
          <div className="space-y-2 text-sm">
            <div className="flex items-start justify-between gap-2">
              <p className="min-w-0 break-words font-semibold text-black">{u.full_name}</p>
              <StatusBadge status={u.status} />
            </div>
            <p className="break-all text-[13px] text-[var(--color-text-secondary)]">
              {[u.role.charAt(0).toUpperCase() + u.role.slice(1), u.phone || u.email, u.role === "customer" ? u.home_center_name : null, u.role === "customer" ? u.home_city : null].filter(Boolean).join(" · ")}
            </p>
            {u.role === "manager" && (
              <div className="flex items-center gap-2 text-[13px]" onClick={(e) => e.stopPropagation()}>
                WhatsApp Alerts <ManagerAlertsToggle userId={u.id} enabled={u.whatsapp_new_booking_alerts !== false} name={u.full_name} />
              </div>
            )}
            {userActions(u)}
          </div>
        )}
        isLoading={isLoading}
        data={data?.data || []}
        error={usersError}
        onRetry={() => void refetchUsers()}
        emptyTitle={debounced ? `No Users Match “${search.trim()}”` : "No Users Found"}
        onRowClick={(u) => (u.role === "customer" ? setDetailCustomerId(u.id) : openEdit(u))}
        columns={[
          { header: "Name", accessor: (u) => <span className="block font-medium text-black sm:min-w-[9rem]">{u.full_name}</span> },
          { header: "Contact", accessor: (u) => u.email || u.phone || "—" },
          { header: "Role", accessor: (u) => <span className="capitalize">{u.role}</span> },
          { header: "Center", accessor: (u) => <span className="whitespace-nowrap">{u.role === "customer" ? u.home_center_name || "—" : "—"}</span> },
          {
            header: "City",
            accessor: (u) =>
              u.role === "customer" && (u.home_city || u.home_pincode)
                ? <span className="whitespace-nowrap">{[u.home_city, u.home_pincode].filter(Boolean).join(" · ")}</span>
                : "—",
          },
          { header: "Status", accessor: (u) => <StatusBadge status={u.status} /> },
          ...(role === "" || role === "manager"
            ? [
                {
                  header: "Alerts",
                  accessor: (u: User) =>
                    u.role === "manager" ? (
                      <ManagerAlertsToggle userId={u.id} enabled={u.whatsapp_new_booking_alerts !== false} name={u.full_name} />
                    ) : (
                      <span className="text-gray-300">—</span>
                    ),
                },
              ]
            : []),
          { header: "", accessor: (u) => userActions(u) },
        ]}
      />

      {data && data.meta.total_pages > 1 && (
        <div className="flex justify-center gap-2">
          <Button size="sm" variant="outline" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>
            Previous
          </Button>
          <Button size="sm" variant="outline" disabled={page >= data.meta.total_pages} onClick={() => setPage((p) => p + 1)}>
            Next
          </Button>
        </div>
      )}

      <Modal open={open} onClose={() => setOpen(false)} title="Add Staff Account">
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            setError("");
            if (form.phone && !validateIndianMobile(form.phone)) {
              setError("Enter a valid 10-digit mobile number.");
              return;
            }
            if (!form.email && !form.phone) {
              setError("Add an email or a phone number — it's how they sign in.");
              return;
            }
            if (form.role === "manager" && !form.service_center_id) {
              setError("Pick the service center this manager runs.");
              return;
            }
            if (form.role === "captain") {
              const payError = payDraftError(pay);
              if (payError) {
                setError(payError);
                return;
              }
            }
            if (form.role === "supervisor" && centerScope !== null && centerScope.length === 0) {
              setError("Pick at least one service center, or choose All Service Centers.");
              return;
            }
            createStaffMutation.mutate();
          }}
        >
          <Input label="Full Name" value={form.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} required />
          <Input label="Email" type="email" autoCapitalize="none" autoCorrect="off" spellCheck={false} value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value.toLowerCase() })} />
          <Input
            label="Phone"
            type="tel"
            inputMode="numeric"
            placeholder="10-digit mobile"
            value={form.phone}
            onChange={(e) => setForm({ ...form, phone: cleanMobileInput(e.target.value) })}
          />
          <Input
            label="Temporary Password"
            type="password"
            minLength={8}
            autoComplete="new-password"
            hint="At least 8 characters. Share it privately — they must set their own password on first login."
            value={form.password}
            onChange={(e) => setForm({ ...form, password: e.target.value })}
            required
          />
          <Select label="Role" value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value as UserRole })}>
            <option value="captain">Captain</option>
            <option value="manager">Manager</option>
            <option value="supervisor">Supervisor</option>
            <option value="admin">Admin</option>
          </Select>
          <Select label="Service Center" value={form.service_center_id} onChange={(e) => setForm({ ...form, service_center_id: e.target.value })}>
            <option value="">Not Assigned</option>
            {(centers?.data || []).map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </Select>
          {centersError}
          {form.role === "captain" && <PayFields value={pay} onChange={setPay} prefilled={payPrefilled} />}
          {form.role === "supervisor" && (
            <>
              <SupervisorPermissionsEditor value={permissions} onChange={setPermissions} />
              <CenterScopePicker value={centerScope} onChange={setCenterScope} centers={centers?.data || []} />
            </>
          )}
          {error && <p className="text-sm text-[var(--color-error)]">{error}</p>}
          <Button type="submit" className="w-full" isLoading={createStaffMutation.isPending}>
            Create Account
          </Button>
        </form>
      </Modal>

      <Modal open={!!editUser} onClose={() => setEditUser(null)} title={`Edit ${editUser?.full_name || "User"}`}>
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            setEditError("");
            if (editForm.phone !== (editUser?.phone || "") && !validateIndianMobile(editForm.phone)) {
              setEditError("Enter a valid 10-digit mobile number.");
              return;
            }
            if (editForm.role === "supervisor" && editCenterScope !== null && editCenterScope.length === 0) {
              setEditError("Pick at least one service center, or choose All Service Centers.");
              return;
            }
            updateMutation.mutate();
          }}
        >
          <Input label="Full Name" value={editForm.full_name} onChange={(e) => setEditForm({ ...editForm, full_name: e.target.value })} required />
          <Input
            label="Phone"
            type="tel"
            inputMode="numeric"
            value={editForm.phone}
            onChange={(e) => setEditForm({ ...editForm, phone: cleanMobileInput(e.target.value) })}
            placeholder="10-digit mobile"
            hint={editUser?.role === "manager" ? "New-booking alerts go to this number on WhatsApp. Use the manager's own number, not the business WhatsApp number." : undefined}
          />
          {editUser && editUser.role !== "customer" && (
            <>
              <Select label="Role" value={editForm.role} onChange={(e) => setEditForm({ ...editForm, role: e.target.value as UserRole })}>
                <option value="captain">Captain</option>
                <option value="manager">Manager</option>
                <option value="supervisor">Supervisor</option>
                <option value="admin">Admin</option>
              </Select>
              <Select
                label="Service Center"
                value={editForm.service_center_id}
                onChange={(e) => setEditForm({ ...editForm, service_center_id: e.target.value })}
              >
                <option value="">Not Assigned</option>
                {(centers?.data || []).map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </Select>
              {centersError}
              {editUser.role === "captain" && (
                <p className="text-xs text-[var(--color-text-secondary)]">
                  Pay, deposit and kit are edited on the{" "}
                  <Link to={`/admin/captain-salary?captain=${editUser.id}&tab=terms`} className="font-semibold text-[#0A66F0] hover:underline">
                    Captain Salary page
                  </Link>
                  .
                </p>
              )}
              {editForm.role === "manager" && !editForm.service_center_id && (
                <p className="text-xs text-amber-600">
                  A manager with no center can't sell/assign plans, or see their own Subscriptions or KPI pages.
                </p>
              )}
              {editForm.role === "supervisor" && (
                <>
                  <SupervisorPermissionsEditor value={editPermissions} onChange={setEditPermissions} />
                  <CenterScopePicker value={editCenterScope} onChange={setEditCenterScope} centers={centers?.data || []} />
                </>
              )}
            </>
          )}
          {editError && <p className="text-sm text-[var(--color-error)]">{editError}</p>}
          <Button type="submit" className="w-full" isLoading={updateMutation.isPending}>
            Save Changes
          </Button>
        </form>
      </Modal>

      <CustomerDetailDrawer customerId={detailCustomerId} onClose={() => setDetailCustomerId(null)} />
      <StaffResetPasswordDialog staff={resetFor} onClose={() => setResetFor(null)} />
    </div>
  );
}
