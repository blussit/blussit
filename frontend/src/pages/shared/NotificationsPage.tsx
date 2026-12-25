import { useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { Bell, BellOff, ChevronRight } from "lucide-react";
import { notificationApi } from "../../api/engagement";
import { useAuth } from "../../context/AuthContext";
import { Button, Card, EmptyState, ErrorState, Skeleton } from "../../components/ui";
import { formatDateTime } from "../../lib/date";
import { notificationTargetPath } from "../../lib/notifications";
import type { Notification } from "../../types";

/** Every ["notifications", …] cache entry (this page, the bell, the customer shell) shares this shape. */
type NotifList = { data: Notification[]; unread_count: number };
type Snapshot = [readonly unknown[], NotifList | undefined][];

export default function NotificationsPage() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const { user } = useAuth();
  const [page, setPage] = useState(1);
  // Opening the page asks the server to tidy a manager's old read alerts (it keeps the
  // latest few); every refetch after that — a "Mark All Read" included — leaves them on
  // screen, so what was just read doesn't vanish until the next visit.
  const justOpened = useRef(true);
  const { data, isLoading, isError, isFetching, refetch } = useQuery({
    queryKey: ["notifications", page],
    queryFn: () => {
      const fresh = justOpened.current;
      justOpened.current = false;
      return notificationApi.list({ page, page_size: 15, history: true, fresh });
    },
    refetchOnMount: "always",
  });

  // Optimistic: the row and the unread badge flip at once; a failed call restores the snapshot.
  const patchAll = async (patch: (l: NotifList) => NotifList) => {
    await queryClient.cancelQueries({ queryKey: ["notifications"] });
    const snapshot: Snapshot = queryClient.getQueriesData<NotifList>({ queryKey: ["notifications"] });
    queryClient.setQueriesData<NotifList>({ queryKey: ["notifications"] }, (old) => (old && Array.isArray(old.data) ? patch(old) : old));
    return { snapshot };
  };
  const rollback = (ctx?: { snapshot: Snapshot }) => ctx?.snapshot.forEach(([key, value]) => queryClient.setQueryData(key, value));

  const markReadMutation = useMutation({
    mutationFn: notificationApi.markRead,
    onMutate: (id: string) =>
      patchAll((l) => {
        const wasUnread = l.data.some((n) => n.id === id && !n.is_read);
        return {
          ...l,
          data: l.data.map((n) => (n.id === id ? { ...n, is_read: true } : n)),
          unread_count: wasUnread ? Math.max(0, l.unread_count - 1) : l.unread_count,
        };
      }),
    onError: (_e, _id, ctx) => rollback(ctx),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["notifications"] }),
  });

  const openNotification = (n: Notification) => {
    if (!n.is_read) markReadMutation.mutate(n.id);
    const path = user ? notificationTargetPath(n, user.role) : null;
    if (path) navigate(path);
  };

  const markAllReadMutation = useMutation({
    mutationFn: notificationApi.markAllRead,
    onMutate: () => patchAll((l) => ({ ...l, data: l.data.map((n) => ({ ...n, is_read: true })), unread_count: 0 })),
    onError: (_e, _v, ctx) => rollback(ctx),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["notifications"] }),
  });

  return (
    <div className={`mx-auto max-w-2xl space-y-6 ${user?.role === "captain" ? "pt-4" : ""}`}>
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-[var(--color-text-primary)]">Notifications</h1>
          <p className="mt-1 text-sm text-[var(--color-text-secondary)]">{data?.unread_count || 0} unread</p>
        </div>
        <Button
          variant="outline"
          size="sm"
          isLoading={markAllReadMutation.isPending}
          disabled={!data?.unread_count}
          onClick={() => markAllReadMutation.mutate()}
        >
          <BellOff className="h-4 w-4" /> Mark All Read
        </Button>
      </div>

      {isLoading ? (
        <div className="space-y-2" aria-busy="true">
          {[0, 1, 2, 3, 4].map((i) => <Skeleton key={i} className="h-16" />)}
        </div>
      ) : isError && !data ? (
        <ErrorState message="Couldn't load your notifications." busy={isFetching} onRetry={() => void refetch()} />
      ) : !data?.data.length ? (
        user?.role === "manager" ? (
          <EmptyState icon={Bell} title="You're All Caught Up" description="New alerts show here. Read ones are kept for a day." />
        ) : (
          <EmptyState icon={Bell} title="No Notifications Yet" />
        )
      ) : (
        <div className="space-y-2">
          {data.data.map((n) => {
            const path = user ? notificationTargetPath(n, user.role) : null;
            return (
              <Card
                key={n.id}
                className={`cursor-pointer p-4 transition-colors hover:bg-gray-50 ${!n.is_read ? "border-[var(--color-primary)]" : ""}`}
                onClick={() => openNotification(n)}
              >
                <div className="flex items-start justify-between gap-3">
                  <div>
                    <p className="text-sm font-semibold text-[var(--color-text-primary)]">{n.title}</p>
                    <p className="mt-0.5 text-sm text-[var(--color-text-secondary)]">{n.message}</p>
                    <p className="mt-1.5 text-xs text-gray-400">{formatDateTime(n.created_at)}</p>
                  </div>
                  <div className="flex shrink-0 items-center gap-2">
                    {!n.is_read && <span className="h-2 w-2 rounded-full bg-[var(--color-primary)]" />}
                    {path && <ChevronRight className="h-4 w-4 text-gray-300" />}
                  </div>
                </div>
              </Card>
            );
          })}
        </div>
      )}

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
    </div>
  );
}
