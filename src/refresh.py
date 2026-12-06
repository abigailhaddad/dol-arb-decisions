"""Weekly refresh: re-read both ARB listings, rebuild, fetch text for new documents, merge, upload.

    python src/refresh.py --dry-run     # everything but the upload; writes out/decisions.parquet
    HF_TOKEN=... python src/refresh.py

About 360 listing requests and one per new document, one second apart. Rows are keyed by decision_id; the new
build wins, and rows no longer on either listing are kept. The run stops without uploading if a fetch fails,
a listing parses to far fewer rows than before, or the merge would shrink the table. With no HF_TOKEN it
stops at once (nonzero), so a scheduled run never looks green without having done its job. Documents whose
text fetch failed earlier ("HTTP n", "error: ...", "pdftotext error") are fetched again, MAX_RETRY per run.
After the upload the run fails if more than MAX_FETCH_FAILURES fetches got no answer, 403, 429 or 5xx, or if
the newest dated decision is more than STALE_DAYS old.
"""
import json, os, subprocess, sys, time
from datetime import date
import pandas as pd
import requests

HERE = os.path.dirname(__file__)
sys.path.insert(0, HERE)
from hf_retry import hf_retry  # noqa: E402
REPO = "abigailhaddad/dol-arb-decisions"
FILES = ["decisions.parquet", "decision_text.parquet"]
MAX_RETRY = 50
MAX_FETCH_FAILURES = 3
# Since 2023 the longest gap between two decision dates is 49 days (Sep 30 to Nov 18, 2025, the shutdown), checked
# 2026-12-05 on the 3,421 rows. 90 days means the ARB stopped posting or the listing froze.
STALE_DAYS = 90


def retryable(status):
    """A text_status left by a failed fetch. "HTTP 404" is included (retried, but not counted as a failure)."""
    s = status if isinstance(status, str) else ""
    return s.startswith("HTTP") or s.startswith("error:") or s == "pdftotext error"


def transient_failures(statuses):
    """How many of these text_status values mean no answer, 403, 429 or 5xx (a 404 is a dead link)."""
    n = 0
    for s in statuses:
        if s.startswith("error:") or s == "pdftotext error":
            n += 1
        elif s.startswith("HTTP") and s != "HTTP 404":
            n += 1
    return n


def drop_positional_unlinked(old, new):
    """Rows saved under the old position-numbered ids (UNLINKED-001 ...) are replaced by the same line under its
    hash id. Returns (old without those rows, number dropped). A positional row whose line is no longer on the
    listing is kept, like any other row that left the listing."""
    positional = old["decision_id"].str.fullmatch(r"UNLINKED-\d+")
    replaced = positional & old["listing_line"].isin(set(new.loc[new["decision_id"].str.startswith("UNLINKED-"), "listing_line"]))
    return old[~replaced], int(replaced.sum())


def newest_age(dates, today=None):
    d = pd.to_datetime(pd.Series(list(dates)).dropna().astype(str)).max()
    return d.date(), ((today or date.today()) - d.date()).days


def merge(old, new):
    """New wins by decision_id; rows only in old are kept."""
    kept = old[~old["decision_id"].isin(set(new["decision_id"]))]
    return pd.concat([new, kept], ignore_index=True)


def merge_listing(old_full, new):
    """The fresh build (`new`) wins by decision_id; rows only in the published table are kept. Column order stays
    the published one. (main() used to call merge(new, old_full), which made the OLD row win, so a changed date,
    link or listing flag never reached the table.)"""
    merged = merge(old_full, new)
    cols = list(old_full.columns) + [c for c in merged.columns if c not in old_full.columns]
    return merged[cols]


def attach_text(df, old):
    """Text columns from the published text table (`old`) by url; fetch the rest."""
    import text as textmod
    cols = ["text", "text_chars", "pages", "text_status"]
    have = old.dropna(subset=["url"]).drop_duplicates("url").set_index("url")[cols] if len(old) else pd.DataFrame(columns=cols)
    again = [u for u in have.index[have["text_status"].map(retryable)]][:MAX_RETRY]
    have = have.drop(index=again)
    todo = [u for u in df["url"].dropna().unique() if u not in have.index]
    print(len(todo), "documents to fetch,", len(again), "of them earlier failures", flush=True)
    s = requests.Session()
    got = {}
    for u in todo:
        if not textmod.allowed(u):
            got[u] = {"text": None, "text_chars": 0, "pages": None, "text_status": "not fetched: robots.txt disallows"}
            continue
        time.sleep(1)
        rec = textmod.extract(u, s)
        got[u] = {"text": rec["text"], "text_chars": len(rec["text"] or ""), "pages": rec["pages"],
                  "text_status": rec["text_status"]}
    new = pd.DataFrame.from_dict(got, orient="index", columns=cols)
    lookup = pd.concat([have, new])
    df = df.drop(columns=[c for c in cols if c in df], errors="ignore").join(lookup, on="url")
    return df, got, set(again)


def main():
    dry = "--dry-run" in sys.argv
    if not dry and not os.environ.get("HF_TOKEN"):
        sys.exit("STOP: HF_TOKEN is not set, so this run cannot upload. Add it as a repository secret.")
    hf = f"https://huggingface.co/datasets/{REPO}/resolve/main/"
    old = hf_retry(pd.read_parquet, hf + "decisions.parquet")
    old_text = hf_retry(pd.read_parquet, hf + "decision_text.parquet")
    subprocess.run([sys.executable, os.path.join(HERE, "crawl.py")], check=True)
    import build
    new, report = build.build()
    if len(new) < 0.95 * len(old):
        sys.exit(f"STOP: build has {len(new)} rows, published table has {len(old)}; nothing uploaded")
    new, got, again = attach_text(new, old_text)
    old_full = old.merge(old_text[["decision_id", "text"]], on="decision_id", how="left")
    old_full, replaced_ids = drop_positional_unlinked(old_full, new)
    if replaced_ids:
        print(replaced_ids, "position-numbered UNLINKED rows replaced by hash ids")
    merged = merge_listing(old_full, new)
    # a retried document takes its new fetch result (the merge above keeps the old row's text)
    fixed = [u for u in again if not retryable(got[u]["text_status"])]
    for u in again:
        for c, v in got[u].items():
            merged.loc[merged["url"] == u, c] = v
    if len(merged) < len(old) - replaced_ids:
        sys.exit("STOP: merge would shrink the table; nothing uploaded")
    assert merged["decision_id"].is_unique
    added = len(merged) - (len(old) - replaced_ids)
    failures = transient_failures(r["text_status"] for r in got.values())
    newest, age = newest_age(merged["decision_date"])
    build.write(merged)
    json.dump(report, open("out/report.json", "w"), indent=1, default=str)
    print({"rows": len(merged), "added": added, "retried": len(again), "retried_now_ok": len(fixed),
           "positional_unlinked_replaced": replaced_ids, "transient_failures": failures,
           "newest": str(newest), "newest_age_days": age})
    if dry:
        print("dry run: nothing uploaded")
        return
    def norm(d):
        return d.sort_values("decision_id").reset_index(drop=True).astype(str)
    now = pd.read_parquet("out/decisions.parquet")
    if added == 0 and not fixed and not replaced_ids and list(now.columns) == list(old.columns) and norm(now).equals(norm(old)):
        print("nothing changed")
    else:
        from huggingface_hub import CommitOperationAdd, HfApi
        ops = [CommitOperationAdd(path_in_repo=f, path_or_fileobj=f"out/{f}") for f in FILES]
        hf_retry(HfApi().create_commit, repo_id=REPO, repo_type="dataset", operations=ops,
                 commit_message=f"Refresh: +{added} decisions, {len(fixed)} earlier failed fetches fixed")
    # Checked after the upload, so what was fetched is kept; the failing run is what alerts the owner.
    if failures > MAX_FETCH_FAILURES:
        sys.exit(f"FAILED: {failures} document fetches got no answer, 403, 429 or 5xx (limit {MAX_FETCH_FAILURES}); "
                 "they are stored with their error and retried on the next run")
    if age > STALE_DAYS:
        sys.exit(f"FAILED: newest decision is {newest}, {age} days old (limit {STALE_DAYS}); "
                 "the ARB stopped posting or its listing is frozen")


if __name__ == "__main__":
    main()
