import { useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";
import { DailyQuota, fetchQuota } from "../api/client";

function QuotaMeter({ label, usage }: { label: string; usage: DailyQuota["chats"] }) {
  const left = Math.max(0, usage.limit - usage.used);
  return (
    <div className="quota-meter">
      <div className="quota-row">
        <span>{label}</span>
        <strong>{left.toLocaleString()} / {usage.limit.toLocaleString()} left</strong>
      </div>
      <progress
        aria-label={`${label} remaining`}
        value={left}
        max={usage.limit}
        aria-valuetext={`${left} of ${usage.limit} remaining`}
      />
    </div>
  );
}

export function QuotaPanel({ version }: { version: number }) {
  const [quota, setQuota] = useState<DailyQuota | null>(null);
  const [failed, setFailed] = useState(false);
  const [revision, setRevision] = useState(0);
  const refresh = () => setRevision((value) => value + 1);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    let timer: number | undefined;
    fetchQuota(signal).then((data) => {
      if (signal.aborted) return;
      setQuota(data);
      setFailed(false);
      const delay = Date.parse(data.resets_at) - Date.now() + 1000;
      timer = window.setTimeout(refresh, Math.max(60000, delay));
    }).catch(() => {
      if (!signal.aborted) setFailed(true);
    });
    window.addEventListener("focus", refresh);
    return () => {
      controller.abort();
      window.clearTimeout(timer);
      window.removeEventListener("focus", refresh);
    };
  }, [version, revision]);

  return (
    <section className="daily-quota" aria-label="Daily AI quota">
      <div className="quota-row">
        <strong>Daily AI quota</strong>
        <button type="button" className="icon-btn" onClick={refresh} aria-label="Refresh daily quota">
          <RefreshCw size={14} aria-hidden="true" />
        </button>
      </div>
      <div aria-live="polite">
        {failed ? <small>Usage unavailable. Try refreshing.</small> : !quota ? (
          <small>Loading usage…</small>
        ) : (
          <>
            <QuotaMeter label="Chats" usage={quota.chats} />
            <QuotaMeter label="Upload chunks" usage={quota.chunks} />
            <small>
              Resets daily at{" "}
              <time dateTime={quota.resets_at}>
                {new Date(quota.resets_at).toLocaleTimeString(undefined, {
                  hour: "numeric", minute: "2-digit", timeZoneName: "short",
                })}
              </time>
            </small>
          </>
        )}
      </div>
    </section>
  );
}
