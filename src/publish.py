"""10分ごとに実行: 投稿時刻が来た approved の投稿を1件ずつ公開（Threadsのみ）"""
import os, time, datetime, requests
from .common import load, now, iter_posts, save_post, killed, scrub

S = load("config/settings.yaml")
TH = "https://graph.threads.net/v1.0"
SLOTS = {"threads": [7, 12, 18, 21]}   # 公開時刻（JST）。朝は「今日の相性ベスト3」、昼・夕方・夜は本編。反応を見て、あとで時刻を調整する

def post_threads(text, topic=""):
    """Threadsに投稿する。トピックを付けて失敗したときは、付けずにもう一度試す"""
    uid, tok = os.environ["THREADS_USER_ID"], os.environ["THREADS_TOKEN"]
    def create(with_topic):
        params = {"media_type": "TEXT", "text": text, "access_token": tok}
        if with_topic and topic: params["topic_tag"] = topic
        return requests.post(f"{TH}/{uid}/threads", params=params, timeout=60)
    c = create(True)
    if c.status_code >= 400 and topic:
        print("トピック付きで失敗したため、トピックなしで再試行:", c.text[:200]); c = create(False)
    c.raise_for_status(); time.sleep(5)
    r = requests.post(f"{TH}/{uid}/threads_publish", params={"creation_id": c.json()["id"], "access_token": tok}, timeout=60)
    r.raise_for_status(); return r.json()["id"]

def trip_if_failing():
    """直近の2件が連続でエラーなら（今回の分を含めて）、自動でKILL_SWITCHをONにして止める"""
    from .common import ROOT
    errs = [p for _, p in iter_posts() if p["status"] in ("published", "error")]
    errs.sort(key=lambda p: p.get("published_at") or p["created"])
    if len(errs) >= 2 and all(p["status"] == "error" for p in errs[-2:]):
        (ROOT / "config/KILL_SWITCH").write_text("ON\n"); print("連続エラーのため停止")

def main():
    """その日の公開時刻を過ぎていて、まだ公開していない枠があれば1件公開する。
    GitHubの自動実行が遅れたり飛ばされたりしても、次に動いたときに追いつく"""
    if killed(): print("KILL_SWITCH ON: skip"); return
    if not S.get("auto_publish", False): print("auto_publish が false のため、公開しない"); return
    t = now(); today = t.date().isoformat()
    for kind, slots in SLOTS.items():
        due = [h for h in slots if h <= t.hour]                 # もう時刻を過ぎた枠の数
        posts = [p for _, p in iter_posts() if p["kind"] == kind]
        done = sum(1 for p in posts if p.get("status") == "published" and str(p.get("published_at", "")).startswith(today))
        yday = (t.date() - datetime.timedelta(days=1)).isoformat()      # 昨日作られて、まだ出ていない分だけを、今日の枠に足す（1日だけ繰り越し）
        carry = sum(1 for p in posts if p.get("status") == "approved" and str(p.get("created", "")).startswith(yday))
        if done >= len(due) + carry: continue
        last = max((str(p.get("published_at")) for p in posts if p.get("status") == "published" and p.get("published_at")), default=None)
        if last and (t - datetime.datetime.fromisoformat(last)).total_seconds() < 3600: continue   # 前の公開から1時間あける（同じ時台にまとめて出さない）
        for path, post in iter_posts():
            if post["kind"] == kind and post["status"] == "approved" and yday <= post["created"][:10] <= today:   # 昨日と今日の分だけ（確認のために公開を止めていた間の古い投稿は、まとめて出さない）
                try:
                    pid = post_threads(post["text"], post.get("topic", ""))
                    post.update(status="published", published_id=pid, published_at=now().isoformat())
                except Exception as e:
                    post.update(status="error", error=scrub(e)[:500])
                    trip_if_failing()
                save_post(post); print(post["id"], post["status"]); break

if __name__ == "__main__":
    main()
