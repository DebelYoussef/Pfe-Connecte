import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";
import {
  listNotifications as listStudentNotifications,
  markNotificationRead as markStudentNotificationRead,
  markAllNotificationsRead as markStudentNotificationsRead,
} from "../services";
import { getUser } from "../auth";
import { getNotificationErrorMessage } from "../lib/notificationRouting";
const Context = createContext(null);
const studentService = {
  listNotifications: listStudentNotifications,
  markNotificationRead: markStudentNotificationRead,
  markAllRead: markStudentNotificationsRead,
};
const PAGE_SIZE = 20;

export function NotificationsProvider({
  children,
  service = studentService,
}) {
  const [items, setItems] = useState([]);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState(null);
  const [nextCursor, setNextCursor] = useState(null);
  const load = useCallback(async ({ append = false, cursor } = {}) => {
    if (append) setLoadingMore(true);
    else setLoading(true);
    setError(null);
    try {
      const data = await service.listNotifications({ limit: PAGE_SIZE, cursor });
      setItems((current) =>
        append
          ? [
              ...current,
              ...(data.items || []).filter(
                (item) => !current.some((loaded) => loaded.id === item.id),
              ),
            ]
          : data.items || [],
      );
      setNextCursor(data.nextCursor || null);
      return data;
    } catch (loadError) {
      setError(
        { ...loadError, message: getNotificationErrorMessage(loadError) },
      );
      return null;
    } finally {
      if (append) setLoadingMore(false);
      else setLoading(false);
    }
  }, [service]);
  useEffect(() => {
    let active = true;
    let timer = null;
    const startTimer = () => {
      if (timer) window.clearInterval(timer);
      timer = window.setInterval(refreshVisible, 60000);
    };
    const refreshVisible = () => {
      if (active && !document.hidden && getUser()) {
        void load();
      }
    };
    const refreshSession = () => {
      if (!getUser()) {
        active = false;
        if (timer) window.clearInterval(timer);
        timer = null;
        setItems([]);
        setNextCursor(null);
        setError(null);
        setLoading(false);
        return;
      }
      if (!active) active = true;
      startTimer();
      void load();
    };
    if (getUser()) {
      void load();
      startTimer();
    } else {
      setLoading(false);
    }
    window.addEventListener("focus", refreshVisible);
    window.addEventListener("storage", refreshSession);
    window.addEventListener("pfe:session-updated", refreshSession);
    document.addEventListener("visibilitychange", refreshVisible);
    return () => {
      active = false;
      if (timer) window.clearInterval(timer);
      window.removeEventListener("focus", refreshVisible);
      window.removeEventListener("storage", refreshSession);
      window.removeEventListener("pfe:session-updated", refreshSession);
      document.removeEventListener("visibilitychange", refreshVisible);
    };
  }, [load]);
  const unread = items.filter((item) => !item.read).length;
  const markRead = useCallback(async (id) => {
    try {
      await service.markNotificationRead(id);
    } catch (markError) {
      if (markError?.status !== 404) throw markError;
    }
    setItems((current) =>
      current.map((item) => (item.id === id ? { ...item, read: true } : item)),
    );
  }, [service]);
  const markAll = useCallback(async () => {
    const snapshot = items;
    if (!snapshot.some((item) => !item.read)) return;
    setItems(snapshot.map((item) => ({ ...item, read: true })));
    try {
      await service.markAllRead();
    } catch (markError) {
      setItems(snapshot);
      throw markError;
    }
  }, [items, service]);
  const loadMore = useCallback(async () => {
    if (!nextCursor || loadingMore) return null;
    return load({ append: true, cursor: nextCursor });
  }, [load, loadingMore, nextCursor]);
  const refresh = useCallback(() => load(), [load]);
  const value = useMemo(
    () => ({
      items,
      unread,
      unreadCount: unread,
      loading,
      loadingMore,
      error,
      nextCursor,
      markRead,
      markAll,
      loadMore,
      refresh,
      refreshOnOpen: true,
      hasMore: Boolean(nextCursor),
    }),
    [
      items,
      unread,
      loading,
      loadingMore,
      error,
      nextCursor,
      markRead,
      markAll,
      loadMore,
      refresh,
    ],
  );
  return (
    <Context.Provider value={value}>{children}</Context.Provider>
  );
}
// eslint-disable-next-line react-refresh/only-export-components
export function useNotifications() {
  return useContext(Context);
}
