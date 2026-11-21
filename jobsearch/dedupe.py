"""The same job saved twice: a repost, one listing per country, or the same job on LinkedIn and on the
company's own board. Matched by company and title (ignoring case, punctuation, gender tags like (f/m/d)
and workload like 80-100%).

- If you already acted on the job (any status but 'new'), it stays as it is: the other listing is only
  added to its `also_listed` links, so a skipped or applied job never comes back to the Inbox.
- If it's still 'new', the newest listing becomes the job and the older folders are folded into it
  (their links go to `also_listed`, then the folder is removed). Folders holding more than posting.md
  (notes, letters, snapshots) are never removed - they count as acted on.
"""
import re
import shutil

from .jobs import JOBS, all_jobs, join_front_matter, split_front_matter, today

LEGAL = r"\b(ag|gmbh|inc|ltd|llc|plc|sa|sarl|se|bv|nv|oy|ab|as|spa|srl|co|corp|corporation|limited|group)\b"
GENDER = r"\b[fmwdxh](?:\s*/\s*[fmwdxh])+\b|\ball[- ]genders?\b|\bgn\b"
WORKLOAD = r"\d{1,3}\s*(?:-|–|to)\s*\d{1,3}\s*%|\d{1,3}\s*%"


def _words(text):
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def key(company, title):
    """('acme', 'senior platform engineer') - two adverts with the same key are the same job."""
    c = _words(re.sub(LEGAL, " ", _words(str(company or "").lower())))
    t = re.sub(WORKLOAD, " ", re.sub(GENDER, " ", str(title or "").lower()))
    return c, _words(t)


def listing(meta):
    """How one advert is remembered in another job's also_listed."""
    out = {"url": meta.get("url"), "location": meta.get("location"), "source": meta.get("source"),
           "seen": meta.get("posted") or meta.get("fetched") or today()}
    return {k: v for k, v in out.items() if v}


def acted_on(job):
    """True if the job folder must be kept: you changed its status or added files to it."""
    if job.get("status", "new") != "new" or job.get("via"):  # via: linked to a recruiter conversation
        return True
    folder = JOBS / job["id"]
    return any(p.name != "posting.md" for p in folder.iterdir()) if folder.is_dir() else True


class Index:
    """Saved jobs by key, kept up to date while a fetch adds and folds jobs."""

    def __init__(self, jobs=None):
        self.by_key = {}
        for j in all_jobs() if jobs is None else jobs:
            self.add(j)

    def add(self, job):
        self.by_key.setdefault(key(job.get("company"), job.get("title")), []).append(job)

    def remove(self, job_id):
        for group in self.by_key.values():
            group[:] = [j for j in group if j["id"] != job_id]

    def matches(self, company, title):
        return list(self.by_key.get(key(company, title), []))


def _edit(job_id, change):
    p = JOBS / job_id / "posting.md"
    meta, body = split_front_matter(p.read_text(encoding="utf-8"))
    meta, body = change(meta, body)
    p.write_text(join_front_matter(meta, body), encoding="utf-8")
    return meta


def _same(a, b):
    from .fetch import same_url
    return same_url(a) == same_url(b)


def _add_links(meta, links):
    have = [meta.get("url")] + [x.get("url") for x in meta.get("also_listed") or []]
    for link in links:
        if link.get("url") and not any(_same(link["url"], h) for h in have if h):
            meta.setdefault("also_listed", []).append(link)
            have.append(link["url"])


def add_listing(job_id, link):
    """Remember another listing of this job on it, without touching anything else."""
    def change(meta, body):
        _add_links(meta, [link])
        return meta, body
    return _edit(job_id, change)


def fold(keep_id, other_ids):
    """Fold untouched 'new' duplicates into keep_id; returns the ids actually folded (removed)."""
    folded = []
    for other_id in other_ids:
        if other_id == keep_id or not (JOBS / other_id / "posting.md").exists():
            continue
        other_meta, other_body = split_front_matter((JOBS / other_id / "posting.md").read_text(encoding="utf-8"))
        if acted_on({"id": other_id, **other_meta}):
            continue

        def change(meta, body, om=other_meta, ob=other_body):
            _add_links(meta, [listing(om)] + list(om.get("also_listed") or []))
            first = min(x for x in (meta.get("first_seen") or meta.get("fetched"), om.get("first_seen") or om.get("fetched")) if x)
            if first and first != meta.get("fetched"):
                meta["first_seen"] = first
            if meta.get("summary_only") and not om.get("summary_only"):  # keep the full advert text
                meta.pop("summary_only")
                body = ob
            for k in ("salary", "posted"):
                if not meta.get(k) and om.get(k):
                    meta[k] = om[k]
            return meta, body
        _edit(keep_id, change)
        shutil.rmtree(JOBS / other_id)
        folded.append(other_id)
    return folded


def cleanup(dry_run=False):
    """Fold the duplicates already saved. Returns [(kept id, [folded ids])]."""
    def newest(group):
        return max(group, key=lambda j: (str(j.get("fetched") or ""), j["id"]))

    done = []
    for group in Index().by_key.values():
        if len(group) < 2:
            continue
        touched = [j for j in group if acted_on(j)]
        fresh = [j for j in group if not acted_on(j)]
        if not fresh or (not touched and len(fresh) < 2):
            continue
        keep = newest(touched or fresh)
        others = [j["id"] for j in fresh if j["id"] != keep["id"]]
        if not others:
            continue
        done.append((keep["id"], others if dry_run else fold(keep["id"], others)))
    return done
