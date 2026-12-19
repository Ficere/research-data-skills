#!/usr/bin/env python3
"""Answer search questions from case.json with verbatim evidence.

Intent routing (keyword based, falls back to content search):
  latest_version   -> version graph current member of the best-matching family
  duplicates       -> identical sha256 groups / near duplicates
  alias            -> alias entries pointing to canonical files
  unreadable       -> files whose extraction status is not ok (and recovery note)
  content          -> token-overlap ranking over title/text, verbatim quote + line

Every answer carries evidence: either a verifiable verbatim `quote` from the
indexed text (with 1-based `line`) or a `sha256` equality (for duplicates/aliases).
Unanswerable questions are returned as status=not_found with a reason; nothing is
invented. Writes <output>/search_answers.json + search_answers.md.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mllib as L  # noqa: E402

STOP = {"version", "versions", "latest", "newest", "current", "final", "file", "files", "document",
        "documents", "paper", "papers", "which", "what", "where", "is", "the", "of", "a", "an", "to",
        "in", "on", "for", "and", "or", "latestversion", "oldest", "previous", "next", "copy", "same"}
CN_LATEST = ("最新", "新版", "当前版", "最后", "最终版", "最新版", "哪一版", "哪个版本", "版本")
CN_DUP = ("重复", "副本", "一模一样", "相同内容", "同一份", "identical")
CN_ALIAS = ("别名", "又名", "别称", "改过名", "改名为", "重命名", "alias", "also known as", "renamed")
CN_UNREAD = ("读不了", "无法读取", "打不开", "损坏", "缺失", "恢复", "unreadable", "missing", "corrupt", "recover")
CN_LATEST = ("最新", "新版", "当前版", "最后", "最终版", "最新版", "哪一版", "哪个版本", "版本")


def classify(question: str, raw_type: str = ""):
    q = question.lower()
    t = (raw_type or "").lower()
    if t in ("latest_version", "version", "duplicates", "duplicate", "alias", "aliases", "unreadable",
             "missing", "recovery", "content", "search", "lookup", "metadata"):
        if t in ("duplicate",):
            return "duplicates"
        if t in ("aliases",):
            return "alias"
        if t in ("missing", "recovery"):
            return "unreadable"
        if t in ("search", "lookup"):
            return "content"
        if t in ("version",):
            return "latest_version"
        return t
    if any(k in q for k in ("latest", "newest", "current version", "most recent", "latest version")) or any(k in q for k in CN_LATEST):
        return "latest_version"
    if any(k in q for k in ("duplicate", "duplicates", "same content", "identical", "copy of")) or any(k in q for k in CN_DUP):
        return "duplicates"
    if any(k in q for k in ("alias", "aliases", "also known as", "renamed", "a.k.a")) or any(k in q for k in CN_ALIAS):
        return "alias"
    if any(k in q for k in ("unreadable", "missing", "corrupt", "recover", "cannot open", "broken",
                             "could not be read", "cannot be read", "not readable", "failed to read",
                             "could not be extracted", "cannot read", "unable to read", "failed to open")) or any(k in q for k in CN_UNREAD):
        return "unreadable"
    return "content"


def qtokens(question: str):
    toks = L.tokens(question) - STOP
    # also keep alphanumeric file-ish tokens even if short
    for m in re.finditer(r"[A-Za-z0-9][A-Za-z0-9_\-\.]{2,}", question):
        t = m.group(0).lower().strip(".-_")
        if t and t not in STOP:
            toks.add(t)
    return toks


def excerpt_for(rec: dict, toks: set[str]):
    """Pick the paragraph/line with the highest query-token overlap; return verbatim quote + line."""
    text = rec.get("text") or ""
    best, best_score = "", 0
    for para in [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()] or ([text.strip()] if text.strip() else []):
        low = para.lower()
        score = sum(1 for t in toks if t in low)
        if score > best_score or (score == best_score and score > 0 and len(para) < len(best)):
            best, best_score = para, score
    if not best and text.strip():
        best = text.strip().splitlines()[0]
    if len(best) > 360:
        # trim at sentence boundary if possible, keeping the quote verbatim
        cut = max(best.find(". ", 160), best.find("。", 160))
        best = best[:cut + 1] if cut > 0 else best[:360]
    return best.strip(), L.line_of_quote(text, best)


def ev_for(rec, index_entry, toks, quote=None, line=None):
    lib_path = (index_entry or {}).get("library_path", "")
    if quote is None:
        quote, line = excerpt_for(rec, toks)
    return {"file_id": rec["file_id"], "library_path": lib_path,
            "source_path": rec["path"], "locator": f"line {line}" if line else "document",
            "quote": quote, "sha256": rec["sha256"]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--output", default="/app/output")
    ap.add_argument("--input", default="/input")
    a = ap.parse_args()
    work, out = Path(a.work), Path(a.output)
    out.mkdir(parents=True, exist_ok=True)
    case_info = L.read_json(work / "case_info.json", {}) or {}
    lib = L.read_json(work / "library.json", {}) or {}
    index = L.read_json(out / "index.json", {}) or {}
    graph = L.read_json(out / "version_graph.json", {}) or {}
    plan = L.read_json(work / "plan.json", {}) or {}
    recs = lib.get("records") or []
    by_id = {r["file_id"]: r for r in recs}
    by_path = {r["path"]: r for r in recs}
    idx_by_fid = {e["file_id"]: e for e in (index.get("entries") or [])}
    questions = case_info.get("questions") or []
    answers = []
    for qi, q in enumerate(questions, start=1):
        qid = q.get("query_id") or f"Q{qi:02d}"
        question = q.get("question") or ""
        intent = classify(question, q.get("type") or "")
        toks = qtokens(question)
        ans = {"query_id": qid, "question": question, "intent": intent, "status": "not_found",
               "answer": "", "evidence": [], "candidates": [], "confidence": "low", "notes": []}
        if intent == "latest_version":
            # choose family by token overlap with member names/titles/source paths
            scored = []
            for fam in graph.get("families") or []:
                hay = " ".join([m.get("name", "") + " " + m.get("source_path", "") for m in fam.get("members", [])]).lower()
                score = sum(1 for t in toks if t in hay)
                # boost if question mentions the family/current file basename
                if any(t and t in hay for t in toks):
                    scored.append((score, fam))
            scored.sort(key=lambda x: (-x[0], x[1]["family_id"]))
            if scored and scored[0][0] > 0:
                fam = scored[0][1]
                cur_fid = fam["current"]
                cur = by_id.get(cur_fid) or {}
                ev = []
                for m in fam.get("members", []):
                    r = by_id.get(m["file_id"])
                    if not r:
                        continue
                    if m["file_id"] == cur_fid:
                        quote, line = excerpt_for(r, toks)
                        ev.append(ev_for(r, idx_by_fid.get(r["file_id"]), toks, quote=quote, line=line))
                    ev.append({"file_id": m["file_id"], "library_path": m.get("library_path", ""),
                               "source_path": m.get("source_path", ""), "locator": "version_graph",
                               "role": "current" if m["file_id"] == cur_fid else m["version_role"],
                               "version_token": m.get("version_token"), "sha256": m.get("sha256"),
                               "quote": "", "note": "version relation evidence"})
                ev = [e for e in ev if e.get("quote") or e.get("note")]
                ans.update({"status": "answered",
                            "answer": f"最新版是 {cur.get('name')}（{cur.get('path')}）→ 库内位置 {fam.get('current_library_path')}；"
                                      f"版本族 {fam['family_id']}，顺序 {fam.get('order_newest_to_oldest')}。",
                            "evidence": ev[:6], "confidence": "high" if scored[0][0] >= 2 else "moderate",
                            "candidates": [{"family_id": fam["family_id"], "score": scored[0][0],
                                            "members": [m["name"] for m in fam.get("members", [])]}]})
                if fam.get("supersedes_evidence"):
                    ans["notes"].append("ordering supported by administrative note: " +
                                        str(fam["supersedes_evidence"][0].get("evidence", ""))[:200])
            else:
                ans["answer"] = "未找到与问题匹配的文件/版本族；请给出文件名或标题关键词。"
                ans["notes"].append("no family matched query tokens")
        elif intent == "duplicates":
            groups = []
            for fam in graph.get("families") or []:
                names = [m for m in fam.get("members", []) if m.get("version_role") == "duplicate"]
                if names:
                    groups.append({"family_id": fam["family_id"],
                                   "canonical": next((m for m in fam["members"] if m["version_role"] == "current"), None),
                                   "duplicates": names})
            for dg in plan.get("duplicate_groups") or []:
                pass
            if groups:
                ev = []
                for g in groups:
                    for d in g["duplicates"]:
                        r = by_id.get(d["file_id"])
                        if r:
                            ev.append({"file_id": r["file_id"], "library_path": idx_by_fid.get(r["file_id"], {}).get("library_path", ""),
                                       "source_path": r["path"], "locator": "sha256",
                                       "quote": "", "sha256": r["sha256"],
                                       "note": f"identical sha256 to {g['canonical']['name'] if g['canonical'] else ''}"})
                ans.update({"status": "answered",
                            "answer": f"按 sha256 判定的重复/别名共 {len([g for g in groups])} 组：" +
                                      "; ".join(f"{[d['name'] for d in g['duplicates']]} == {g['canonical']['name'] if g['canonical'] else ''}" for g in groups),
                            "evidence": ev[:8], "confidence": "high", "candidates": groups})
            else:
                ans["answer"] = "未发现内容完全相同的重复文件（按 sha256）。"
                ans["notes"].append("no sha256 duplicate groups; near_duplicates=" + str(len(plan.get("near_duplicates") or [])))
        elif intent == "alias":
            items = []
            for e in index.get("entries") or []:
                for al in e.get("aliases") or []:
                    items.append((al["input_path"], e["library_path"], e["sha256"]))
            for ae in lib.get("alias_entries") or []:
                items.append((ae.get("alias", ""), ae.get("canonical", ""), ""))
            if items:
                ev = []
                for a_path, c_path, sha in items[:8]:
                    r = by_path.get(a_path) or by_id.get(a_path)
                    if r:
                        ev.append({"file_id": r["file_id"], "library_path": c_path, "source_path": r["path"],
                                   "locator": "sha256" if sha else "metadata", "quote": "", "sha256": sha or r["sha256"],
                                   "note": f"alias of {c_path}"})
                uniq = sorted({(a, c) for a, c, _ in items})
                ans.update({"status": "answered",
                            "answer": "别名/改名关系：" + "; ".join(f"{a} → {c}" for a, c in uniq[:10]),
                            "evidence": ev, "confidence": "moderate" if ev else "low"})
            else:
                ans["answer"] = "未发现别名或改名记录。"
                ans["notes"].append("no alias entries in index/library")
        elif intent == "unreadable":
            bad = [r for r in recs if not r["readable"]]
            if bad:
                ev = []
                for r in bad[:8]:
                    quote, line = excerpt_for(r, toks)
                    ev.append({"file_id": r["file_id"], "library_path": idx_by_fid.get(r["file_id"], {}).get("library_path", ""),
                               "source_path": r["path"], "locator": f"line {line}" if line else "extract_status",
                               "quote": quote, "sha256": r["sha256"], "note": r["extract_status"]})
                ans.update({"status": "answered",
                            "answer": f"有 {len(bad)} 个文件无法抽取文本/可能损坏：" +
                                      "; ".join(f"{r['path']} ({r['extract_status']})" for r in bad[:8]) +
                                      "。已保留原样并记录；未按其内容作答。",
                            "evidence": ev, "confidence": "moderate"})
            else:
                ans["answer"] = "所有可索引文件均成功抽取；没有 unreadable/损坏记录。"
                ans["notes"].append("all files readable")
        else:  # content search
            scored = []
            for r in recs:
                if r["role"] in ("task", "case_meta") or not r["readable"]:
                    continue
                hay = (r["name"] + " " + (r["title"] or "") + " " + (r.get("text") or "")[:20000]).lower()
                score = sum(1 for t in toks if t in hay)
                if score > 0:
                    scored.append((score, r))
            scored.sort(key=lambda x: (-x[0], x[1]["path"]))
            if scored:
                best_score = scored[0][0]
                top = [r for s, r in scored[:5] if s >= max(1, best_score - 1)]
                ev = []
                for r in top[:3]:
                    quote, line = excerpt_for(r, toks)
                    ev.append(ev_for(r, idx_by_fid.get(r["file_id"]), toks, quote=quote, line=line))
                ans.update({"status": "answered",
                            "answer": f"在库内 {len(top)} 个文件找到与问题关键词相关的内容（按关键词命中数排序）：" +
                                      "; ".join(r["name"] for r in top[:5]),
                            "evidence": ev, "confidence": "moderate" if best_score >= 2 else "low",
                            "candidates": [{"file_id": r["file_id"], "name": r["name"], "score": s} for s, r in scored[:8]]})
            else:
                ans["answer"] = "库内没有找到与问题关键词匹配的内容。"
                ans["notes"].append("no token match in any readable material")
        ans["evidence"] = [e for e in ans["evidence"] if e.get("quote") or e.get("sha256") or e.get("note")]
        answers.append(ans)
    doc = {
        "case_id": case_info.get("case_id"),
        "rule": "answers cite verbatim quotes (line locators) or sha256 equality; unanswerable -> not_found; no invention",
        "n_questions": len(questions),
        "n_answered": sum(1 for x in answers if x["status"] == "answered"),
        "answers": answers,
    }
    L.write_json(out / "search_answers.json", doc)
    lines = ["# 检索问题与答复（search_answers）", "",
             f"- case: `{doc['case_id']}`；问题 {doc['n_questions']} 个，已答 {doc['n_answered']} 个", ""]
    for x in answers:
        lines.append(f"## {x['query_id']} — {x['question']}")
        lines.append("")
        lines.append(f"- 意图：`{x['intent']}`；状态：`{x['status']}`；置信度：`{x['confidence']}`")
        lines.append(f"- 答复：{x['answer']}")
        for e in x["evidence"]:
            if e.get("quote"):
                lines.append(f"  - 证据：`{e.get('library_path') or e.get('source_path')}` {e.get('locator')}: “{e['quote'][:240]}”")
            elif e.get("sha256"):
                lines.append(f"  - 证据：{e.get('source_path') or e.get('library_path')} sha256 `{e['sha256'][:16]}…` {e.get('note', '')}")
        for n in x.get("notes") or []:
            if str(n).strip():
                lines.append(f"  - 注：{n}")
        lines.append("")
    L.write_text(out / "search_answers.md", "\n".join(lines) + "\n")
    print(f"questions={len(questions)} answered={doc['n_answered']}")
    for x in answers:
        print(f"  {x['query_id']} [{x['intent']}] {x['status']} — {x['answer'][:90]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
