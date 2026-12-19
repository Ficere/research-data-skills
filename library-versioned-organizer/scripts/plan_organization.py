#!/usr/bin/env python3
"""Build a deterministic organisation plan from library.json.

Content-first rules:
  1. identical sha256 -> duplicate (one physical copy kept; others recorded as aliases)
  2. version families from administrative notes > alias map > shared DOI/title/base
     filename key > near-duplicate text (shingle Jaccard >= 0.85)
  3. ordering inside a family: supersedes edges (admin notes first), then explicit
     version tokens (draft<revised<final<accepted<published / vN), then date/year/mtime
  4. category folders from case.json rules if given, else deterministic heuristics
  5. canonical filenames (year_author_title_version) unless the rules say keep names

Writes <work>/plan.json (+ human readable plan.md). Nothing is modified in /input.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mllib as L  # noqa: E402

COPY_LIKE = re.compile(r"(?i)(copy|副本|复制|backup|backup|bak|dup|duplicate|\(\d+\)|副本\s*\d*)")


class UF:
    def __init__(self, ids):
        self.p = {i: i for i in ids}

    def find(self, x):
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            if ra < rb:
                self.p[rb] = ra
            else:
                self.p[ra] = rb


def base_key(name: str) -> str:
    s = name.lower()
    s = re.sub(r"\.(pdf|docx?|txt|md|json|jsonl|csv|tsv|html?|xml|yaml|yml|pptx?|xlsx?|tex|bib|ris|zip)$", "", s)
    s = re.sub(r"(?i)[_\-\. ]*(v(ersion)?[_\-]?\d+(?:\.\d+)?|draft|revised|revision|final|accepted|published|submitted|proof|corrected|updated|preprint)([_\-\. ]*\d+)?", "", s)
    s = re.sub(r"(19|20)\d{2}[-_.]?\d{0,2}[-_.]?\d{0,2}", "", s)
    s = COPY_LIKE.sub("", s)
    s = re.sub(r"[^a-z0-9]+", "", s)
    return s


def default_category(r: dict) -> str:
    role, title, ext = r["role"], (r["title"] or "").lower(), r["ext"]
    if role in ("admin_note", "metadata", "alias_table", "workorder"):
        return "_admin"
    if role == "task" or role == "case_meta":
        return "_meta"
    if not r["readable"]:
        return "_unreadable"
    low = (r["path"] + " " + title).lower()
    if ext in (".csv", ".tsv", ".xlsx", ".xls", ".json", ".jsonl", ".parquet"):
        return "data"
    if any(k in low for k in ("protocol", "sop", "procedure", "方法", "方案", "protocols")):
        return "protocols"
    if any(k in low for k in ("report", "summary", "report", "结果", "报告", "结题")):
        return "reports"
    if any(k in low for k in ("manuscript", "paper", "article", "draft", "final", "论文", "手稿", "投稿", "正文")):
        return "manuscripts"
    if any(k in low for k in ("figure", "fig", "table", "plot", "图")):
        return "figures"
    return "documents"


def category_from_rules(r: dict, rules: dict) -> str:
    cats = rules.get("categories") or rules.get("classification") or rules.get("folders")
    if isinstance(cats, dict):
        cats = [{"name": k, **(v if isinstance(v, dict) else {"keywords": v})} for k, v in cats.items()]
    if isinstance(cats, list):
        hay = " ".join([r["path"], r["title"] or "", r.get("kind", ""), r.get("role", "")]).lower()
        for c in cats:
            if not isinstance(c, dict):
                continue
            name = str(c.get("name") or c.get("category") or c.get("folder") or "").strip()
            if not name:
                continue
            kws = c.get("keywords") or c.get("patterns") or c.get("include") or []
            exts = c.get("extensions") or c.get("ext") or []
            if isinstance(kws, str):
                kws = [kws]
            if isinstance(exts, str):
                exts = [exts]
            if any(str(k).lower() in hay for k in kws):
                return name
            if any(r["ext"].lstrip(".").lower() == str(e).lstrip(".").lower() for e in exts):
                return name
    return default_category(r)


def canonical_name(r: dict, rules: dict, version_role: str, family_id: str) -> str:
    if rules.get("keep_names") or rules.get("rename") is False or r["role"] != "document":
        return re.sub(r"[^A-Za-z0-9._\-]+", "_", r["name"])
    template = str(rules.get("naming_template") or rules.get("rename_template") or "")
    author = r.get("authors") or ""
    first_author = re.split(r"[;,]", author)[0].strip() if author else ""
    if not first_author:
        # fall back to leading alphabetic token of the filename
        m = re.match(r"[A-Za-z]+", r["name"])
        first_author = m.group(0) if m else "na"
    title_slug = L.slug(re.sub(r"\.(pdf|docx?|txt|md|json|csv|tsv)$", "", r["title"] or Path(r["name"]).stem), 44)
    ver = (r.get("version_token") or "").strip() or ("v1" if version_role == "current" else "old")
    ver = re.sub(r"[^A-Za-z0-9._]+", "_", ver)
    ext = r["ext"].lstrip(".") or "dat"
    ctx = {"year": str(r.get("year") or "nd"), "author": L.slug(first_author, 24) or "na",
           "title": title_slug, "version": ver, "ext": ext, "family": family_id,
           "category": "", "file_id": r["file_id"]}
    if template:
        out = template
        for k, v in ctx.items():
            out = out.replace("{" + k + "}", str(v))
        if "." not in Path(out).name:
            out += "." + ext
    else:
        out = f"{ctx['year']}_{ctx['author']}_{ctx['title']}_{ver}.{ext}"
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", default="/app/work")
    a = ap.parse_args()
    work = Path(a.work)
    lib = L.read_json(work / "library.json", {}) or {}
    recs = lib.get("records") or []
    case_info = L.read_json(work / "case_info.json", {}) or {}
    rules = case_info.get("rules") or {}
    if not isinstance(rules, dict):
        rules = {}
    by_id = {r["file_id"]: r for r in recs}
    docs = [r for r in recs if r["role"] == "document"]
    uf = UF([r["file_id"] for r in recs])

    def note(kind, message, **kw):
        notes.append({"kind": kind, "message": message, **kw})

    notes = []
    # --- merge relations -------------------------------------------------------
    # same sha256
    by_sha = {}
    for r in recs:
        by_sha.setdefault(r["sha256"], []).append(r)
    duplicate_groups = []
    for sha, group in by_sha.items():
        if len(group) > 1:
            duplicate_groups.append({"sha256": sha, "file_ids": [g["file_id"] for g in group]})
    for r in docs:
        for other in by_sha[r["sha256"]]:
            if other["file_id"] != r["file_id"] and other["role"] == "document":
                uf.union(r["file_id"], other["file_id"])
    # supersedes edges
    edges = lib.get("supersedes_edges") or []
    edge_pairs = []
    for e in edges:
        if e.get("newer") in by_id and e.get("older") in by_id and e["newer"] != e["older"]:
            uf.union(e["newer"], e["older"])
            edge_pairs.append((e["newer"], e["older"], e.get("text", ""), e.get("source", "")))
    # alias map
    for al in lib.get("alias_entries") or []:
        cid = al.get("canonical_id") or al.get("canonical")
        aid = al.get("alias_id") or al.get("alias")
        if aid in by_id and cid in by_id and aid != cid:
            uf.union(aid, cid)
    # base key, DOI, exact normalized title, near-duplicate text
    by_base, by_doi, by_title = {}, {}, {}
    for r in docs:
        bk = base_key(r["name"])
        if len(bk) >= 4:
            by_base.setdefault(bk, []).append(r["file_id"])
        doi = (r.get("identifiers") or {}).get("doi")
        if doi:
            by_doi.setdefault(doi.lower(), []).append(r["file_id"])
        t = re.sub(r"[^a-z0-9]+", "", (r["title"] or "").lower())
        if len(t) >= 12:
            by_title.setdefault(t, []).append(r["file_id"])
    for mp in (by_base, by_doi, by_title):
        for key, ids in mp.items():
            for x in ids[1:]:
                uf.union(ids[0], x)
    # near duplicates by shingle jaccard
    sh = {}
    for r in docs:
        text = (r.get("text") or "")[:12000]
        sh[r["file_id"]] = L.shingles(text, 5)
    near_dups = []
    for i in range(len(docs)):
        for j in range(i + 1, len(docs)):
            a, b = docs[i], docs[j]
            if a["sha256"] == b["sha256"]:
                continue
            jac = L.jaccard(sh[a["file_id"]], sh[b["file_id"]])
            if jac >= 0.85:
                near_dups.append({"a": a["file_id"], "b": b["file_id"], "jaccard": round(jac, 3)})
                uf.union(a["file_id"], b["file_id"])
    # --- families --------------------------------------------------------------
    groups = {}
    for r in recs:
        groups.setdefault(uf.find(r["file_id"]), []).append(r["file_id"])
    families = []
    fam_counter = 0
    for root, ids in sorted(groups.items()):
        # families only meaningful for documents; admin/meta files stay singletons
        doc_ids = [i for i in ids if by_id[i]["role"] == "document"]
        other_ids = [i for i in ids if by_id[i]["role"] != "document"]
        subgroups = []
        if doc_ids:
            subgroups.append(doc_ids)
        for oid in other_ids:
            subgroups.append([oid])
        for sg in subgroups:
            if len(sg) == 1 and by_id[sg[0]]["role"] != "document":
                continue
            fam_counter += 1
            fid = f"FAM{fam_counter:02d}"
            members = [by_id[i] for i in sg]
            # ordering: topo sort on supersedes edges
            nids = [m["file_id"] for m in members]
            adj = {n: [] for n in nids}
            indeg = {n: 0 for n in nids}
            for newer, older, _, _ in edge_pairs:
                if newer in adj and older in adj:
                    adj[newer].append(older)
                    indeg[older] += 1
            order_key = lambda r: (  # newest first
                -(r.get("version_score") if isinstance(r.get("version_score"), (int, float)) else -1),
                -((r.get("year") or 0)),
                -int((r.get("date_token") or "0").replace("-", "")[:8] or 0),
                -r["mtime"], COPY_LIKE.search(r["name"]) is not None, len(r["name"]), r["path"])
            ready = sorted([n for n in nids if indeg[n] == 0], key=lambda n: order_key(by_id[n]))
            order = []
            remaining = set(nids)
            while remaining:
                if ready:
                    cur = ready.pop(0)
                    if cur not in remaining:
                        continue
                else:
                    # cycle or tie: take best key
                    cur = sorted(remaining, key=lambda n: order_key(by_id[n]))[0]
                    note("cycle", f"version ordering has a cycle in {fid}; resolved deterministically", family_id=fid)
                order.append(cur)
                remaining.discard(cur)
                for nxt in adj[cur]:
                    if nxt in remaining:
                        indeg[nxt] -= 1
                        if indeg[nxt] == 0:
                            ready.append(nxt)
                ready = sorted([r for r in set(ready) if r in remaining], key=lambda n: order_key(by_id[n]))
            # duplicates: one canonical physical file per sha
            seen_sha = {}
            for pos, nid in enumerate(order):
                r = by_id[nid]
                dup_of = None
                if r["sha256"] in seen_sha:
                    dup_of = seen_sha[r["sha256"]]
                elif len([x for x in order if by_id[x]["sha256"] == r["sha256"]]) > 1:
                    # choose canonical: prefer non-copy-like, then current-most position
                    same = [x for x in order if by_id[x]["sha256"] == r["sha256"]]
                    same.sort(key=lambda x: (COPY_LIKE.search(by_id[x]["name"]) is not None, order.index(x), len(by_id[x]["name"])))
                    seen_sha[r["sha256"]] = same[0]
                    if same[0] != nid:
                        dup_of = same[0]
                else:
                    seen_sha[r["sha256"]] = nid
                r["_fam"] = fid
                r["_order_pos"] = pos
                r["_dup_of"] = dup_of
                r["_version_role"] = "duplicate" if dup_of else ("current" if pos == 0 else "superseded")
            # after duplicate removal, first non-duplicate is current
            phys = [by_id[n] for n in order if not by_id[n]["_dup_of"]]
            for k, r in enumerate(phys):
                r["_version_role"] = "current" if k == 0 else "superseded"
            supersedes = []
            for newer, older, text, src in edge_pairs:
                if newer in nids and older in nids:
                    supersedes.append({"newer": newer, "older": older, "evidence": text, "source": src})
            families.append({
                "family_id": fid,
                "members": [{"file_id": n, "name": by_id[n]["name"], "sha256": by_id[n]["sha256"],
                             "version_token": by_id[n]["version_token"], "version_role": by_id[n]["_version_role"],
                             "duplicate_of": by_id[n]["_dup_of"], "order": by_id[n]["_order_pos"]} for n in order],
                "order": order,
                "current": next((n for n in order if by_id[n]["_version_role"] == "current"), order[0]),
                "supersedes": supersedes,
            })
    # --- targets ---------------------------------------------------------------
    plan_ops = []
    conflicts = []
    used_targets = set()
    target_by_fid = {}
    fam_by_fid = {}
    for fam in families:
        for m in fam["members"]:
            fam_by_fid[m["file_id"]] = fam["family_id"]
    op_counter = 0
    for r in recs:
        fid = r["file_id"]
        if r["role"] in ("document", "admin_note", "metadata", "alias_table", "workorder"):
            category = category_from_rules(r, rules)
            fam_id = fam_by_fid.get(fid) if r["role"] == "document" else ""
            if r["role"] == "document":
                if r.get("_dup_of"):
                    op = {"op_id": "", "action": "dedupe", "file_id": fid,
                          "source": r["path"], "target": target_by_fid.get(r["_dup_of"], ""),
                          "sha256": r["sha256"], "family_id": fam_id, "version_role": "duplicate",
                          "reason": f"identical sha256 to {r['_dup_of']} ({by_id[r['_dup_of']]['path']}); recorded as alias, no second copy",
                          "original": {"path": r["path"], "name": r["name"]}}
                    plan_ops.append(op)
                    continue
                cname = canonical_name(r, rules, r["_version_role"], fam_id)
                if r["_version_role"] == "current":
                    target = f"library/{category}/{cname}"
                else:
                    target = f"library/{category}/_versions/{fam_id}/{cname}"
            else:
                target = f"library/_admin/{re.sub(r'[^A-Za-z0-9._\\-]+', '_', r['name'])}"
                cname = Path(target).name
            # collision handling
            if target in used_targets:
                base, ext = target.rsplit(".", 1) if "." in Path(target).name else (target, "")
                alt = f"{base}__{r['sha256'][:8]}" + (f".{ext}" if ext else "")
                conflicts.append({"file_id": fid, "wanted": target, "assigned": alt,
                                  "reason": "target path already taken by a different hash/name"})
                target = alt
            used_targets.add(target)
            target_by_fid[fid] = target
            op_counter += 1
            plan_ops.append({
                "op_id": "", "action": "copy", "file_id": fid, "source": r["path"], "target": target,
                "sha256": r["sha256"], "family_id": fam_id, "version_role": r.get("_version_role", "admin"),
                "reason": ("current version" if r.get("_version_role") == "current" else
                           ("superseded version kept for provenance" if r.get("_version_role") == "superseded" else
                            "administrative/metadata file")),
                "category": category, "canonical_name": cname,
                "original": {"path": r["path"], "name": r["name"]},
            })
        else:
            # task.md / case.json are input metadata, not library documents
            op_counter += 1
            plan_ops.append({"op_id": "", "action": "skip", "file_id": fid, "source": r["path"], "target": "",
                             "sha256": r["sha256"], "family_id": "", "version_role": "input-meta",
                             "reason": f"role={r['role']}: input metadata, not copied into the library",
                             "original": {"path": r["path"], "name": r["name"]}})
    for i, op in enumerate(plan_ops, start=1):
        op["op_id"] = f"OP{i:03d}"
    plan = {
        "case_id": case_info.get("case_id"),
        "rules": rules,
        "policy": {
            "duplicates": "sha256 identical -> one physical copy; others recorded as aliases/dedupe ops",
            "version_order": "admin supersedes notes > version token (draft<revised<final<accepted<published, vN) > year/date/mtime",
            "categories": "case organization_rules if provided, else deterministic filename/title heuristics",
            "naming": rules.get("naming_template") or "year_author_title_version.ext (keep_names if rules say so)",
        },
        "families": families,
        "operations": plan_ops,
        "conflicts": conflicts,
        "near_duplicates": near_dups,
        "duplicate_groups": duplicate_groups,
        "notes": notes,
        "counts": {
            "input_files": len(recs),
            "copy": sum(1 for o in plan_ops if o["action"] == "copy"),
            "dedupe": sum(1 for o in plan_ops if o["action"] == "dedupe"),
            "skip": sum(1 for o in plan_ops if o["action"] == "skip"),
            "families": len(families),
            "multi_version_families": sum(1 for f in families if len(f["members"]) > 1),
            "conflicts": len(conflicts),
        },
    }
    L.write_json(work / "plan.json", plan)
    lines = ["# 整理计划（plan）", "",
             f"- case: `{plan['case_id']}`",
             f"- 输入 {plan['counts']['input_files']} 个文件；计划 copy {plan['counts']['copy']}、"
             f"dedupe {plan['counts']['dedupe']}、skip {plan['counts']['skip']}；"
             f"版本族 {plan['counts']['families']}（多版本 {plan['counts']['multi_version_families']}）；"
             f"冲突 {plan['counts']['conflicts']}", ""]
    lines += ["## 版本族", "", "| 族 | 成员（sha8） | 版本角色 | 顺序 | 当前 |", "|---|---|---|---|---|"]
    for fam in families:
        mem = ", ".join(f"{m['name']}({m['sha256'][:8]})" for m in fam["members"])
        roles = ", ".join(f"{m['file_id']}={m['version_role']}" for m in fam["members"])
        lines.append(f"| {fam['family_id']} | {mem} | {roles} | {' > '.join(fam['order'])} | {fam['current']} |")
    lines += ["", "## 操作", "", "| op | action | source | target | reason |", "|---|---|---|---|---|"]
    for o in plan_ops:
        lines.append(f"| {o['op_id']} | {o['action']} | {o['source']} | {o['target']} | {o['reason']} |")
    if conflicts:
        lines += ["", "## 冲突", ""] + [f"- {c['wanted']} -> {c['assigned']} ({c['reason']})" for c in conflicts]
    L.write_text(work / "plan.md", "\n".join(lines) + "\n")
    print(f"families={len(families)} ops={len(plan_ops)} copy={plan['counts']['copy']} "
          f"dedupe={plan['counts']['dedupe']} skip={plan['counts']['skip']} conflicts={len(conflicts)}")
    for fam in families:
        print(f"  {fam['family_id']}: {[(m['name'], m['version_role']) for m in fam['members']]} current={fam['current']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
