"""Goals and review cycles (roadmap 4.6).

Goals: a person (or their manager) sets goals with an optional measurable target, weight and due date, and records
check-ins as they progress. Visible to the person, their approvers and HR.

Review cycles: HR opens a cycle for a period with its questions and rating scale. Each participant writes a
self-review; their reviewer (supervisor, else an approver from their policy) writes the manager review with a
rating. An *evidence pack* lists the facts from the period — hours, tasks finished, goals and their progress,
blockers, leave — and the reviewer can ask AI for a draft from that evidence, which they edit and submit themselves
(the AI never submits or rates). Employees see the manager review only when HR releases the cycle; they then
acknowledge it, optionally with a comment. Ratings are never ranked or compared on any screen.
"""
import asyncio
from datetime import date
from typing import Any, Dict, List, Optional

from fastapi import Depends, HTTPException
from pydantic import BaseModel

import advanced
import server as core
from plans import has_feature
from worklog import ai, policies

api = core.api
TokenUser = core.TokenUser
HR = ("super_admin", "hr")
GOAL_STATUS = ("on_track", "at_risk", "off_track", "done", "dropped")


class _DB:
    def __getattr__(self, name):
        return getattr(core.db, name)


db = _DB()


async def _need(u: TokenUser):
    if not has_feature(await core.get_company(u.company_id), "reviews"):
        raise HTTPException(402, "Goals and reviews aren't included in your plan")


async def _can_see(u: TokenUser, user_id: str) -> bool:
    return user_id == u.user_id or u.role in HR or await policies.can_approve(u, user_id)


def _day(s: Optional[str], what: str) -> Optional[str]:
    if not s:
        return None
    try:
        return date.fromisoformat(s[:10]).isoformat()
    except ValueError:
        raise HTTPException(400, f"{what} must look like 2026-04-01")


# =====================================================================================
# GOALS
# =====================================================================================
class Metric(BaseModel):
    unit: str = ""
    start: float = 0
    target: float


class GoalIn(BaseModel):
    title: str
    description: Optional[str] = None
    user_id: Optional[str] = None      # default: me
    metric: Optional[Metric] = None
    weight: int = 0                    # 0-100, optional
    due: Optional[str] = None
    cycle_id: Optional[str] = None


@api.post("/goals")
async def create_goal(body: GoalIn, u: TokenUser = Depends(core.current_user)):
    await _need(u)
    owner = body.user_id or u.user_id
    if owner != u.user_id and not await policies.can_approve(u, owner):
        raise HTTPException(403, "You can set goals for yourself and your own people")
    if not 3 <= len(body.title.strip()) <= 200 or not 0 <= body.weight <= 100:
        raise HTTPException(400, "Title 3-200 characters, weight 0-100")
    if body.metric and body.metric.target == body.metric.start:
        raise HTTPException(400, "A target must differ from the starting value")
    doc = {"id": core.gen_id(), "company_id": u.company_id, "user_id": owner, "title": body.title.strip(),
           "description": (body.description or "")[:2000] or None, "weight": body.weight, "due": _day(body.due, "due"),
           "cycle_id": body.cycle_id, "status": "on_track", "metric": body.metric.model_dump() if body.metric else None,
           "current": body.metric.start if body.metric else None, "progress": 0, "check_ins": [],
           "created_by": u.user_id, "created_at": core.now_iso()}
    await db.goals.insert_one(doc)
    doc.pop("_id", None)
    if owner != u.user_id:
        await core.notify(u.company_id, owner, "goal", f"New goal for you: {doc['title']}")
    return doc


@api.get("/goals")
async def list_goals(user_id: Optional[str] = None, u: TokenUser = Depends(core.current_user)):
    who = user_id or u.user_id
    if not await _can_see(u, who):
        raise HTTPException(403, "Not your goals")
    return await db.goals.find({"company_id": u.company_id, "user_id": who, "status": {"$ne": "dropped"}}, {"_id": 0}) \
        .sort("created_at", -1).to_list(200)


class CheckInIn(BaseModel):
    current: Optional[float] = None
    progress: Optional[int] = None     # 0-100, for goals without a metric
    status: Optional[str] = None
    note: Optional[str] = None


def _progress(goal: dict, current: Optional[float], manual: Optional[int]) -> int:
    m = goal.get("metric")
    if m and current is not None:
        return max(0, min(100, round(100 * (current - m["start"]) / (m["target"] - m["start"]))))
    return max(0, min(100, manual if manual is not None else goal.get("progress", 0)))


@api.post("/goals/{gid}/check-in")
async def check_in(gid: str, body: CheckInIn, u: TokenUser = Depends(core.current_user)):
    g = await db.goals.find_one({"id": gid, "company_id": u.company_id}, {"_id": 0})
    if not g or not await _can_see(u, g["user_id"]):
        raise HTTPException(404, "Goal not found")
    if body.status and body.status not in GOAL_STATUS:
        raise HTTPException(400, f"status must be one of {GOAL_STATUS}")
    current = body.current if body.current is not None else g.get("current")
    progress = _progress(g, current, body.progress)
    status = body.status or ("done" if progress >= 100 else g["status"])
    entry = {"at": core.now_iso(), "by": u.user_id, "current": current, "progress": progress, "status": status,
             "note": (body.note or "")[:1000] or None}
    await db.goals.update_one({"id": gid}, {"$set": {"current": current, "progress": progress, "status": status},
                                            "$push": {"check_ins": {"$each": [entry], "$slice": -100}}})
    return await db.goals.find_one({"id": gid}, {"_id": 0})


# =====================================================================================
# REVIEW CYCLES
# =====================================================================================
class Question(BaseModel):
    key: str
    label: str
    for_self: bool = True
    for_manager: bool = True


class CycleIn(BaseModel):
    name: str
    period_start: str
    period_end: str
    self_due: str
    manager_due: str
    questions: List[Question]
    rating_labels: List[str] = ["Below expectations", "Partly meets", "Meets", "Exceeds", "Far exceeds"]
    team_ids: List[str] = []     # empty = everyone except Super Admins


@api.post("/review-cycles")
async def create_cycle(body: CycleIn, u: TokenUser = Depends(core.require_roles(*HR))):
    await _need(u)
    ps, pe = _day(body.period_start, "period_start"), _day(body.period_end, "period_end")
    sd, md = _day(body.self_due, "self_due"), _day(body.manager_due, "manager_due")
    if not (ps < pe and sd <= md) or not 1 <= len(body.questions) <= 15 or not 2 <= len(body.rating_labels) <= 7:
        raise HTTPException(400, "Check the dates (start before end, self review due before manager review), 1-15 questions, 2-7 ratings")
    if len({q.key for q in body.questions}) != len(body.questions):
        raise HTTPException(400, "Question keys must be unique")
    doc = {"id": core.gen_id(), "company_id": u.company_id, "name": body.name.strip()[:80], "period_start": ps, "period_end": pe,
           "self_due": sd, "manager_due": md, "questions": [q.model_dump() for q in body.questions],
           "rating_labels": [r.strip()[:40] for r in body.rating_labels], "team_ids": body.team_ids, "status": "draft",
           "created_by": u.user_id, "created_at": core.now_iso()}
    await db.review_cycles.insert_one(doc)
    doc.pop("_id", None)
    return doc


@api.get("/review-cycles")
async def list_cycles(u: TokenUser = Depends(core.current_user)):
    q: Dict[str, Any] = {"company_id": u.company_id}
    if u.role not in HR:
        q["status"] = {"$ne": "draft"}
    cycles = await db.review_cycles.find(q, {"_id": 0}).sort("created_at", -1).to_list(100)
    for c in cycles:
        if u.role in HR and c["status"] != "draft":
            rows = await db.reviews.find({"cycle_id": c["id"]}, {"_id": 0, "status": 1}).to_list(10000)
            c["progress"] = {s: sum(1 for r in rows if r["status"] == s) for s in
                             ("awaiting_self", "awaiting_manager", "submitted", "acknowledged")}
    return cycles


@api.post("/review-cycles/{cid}/launch")
async def launch(cid: str, u: TokenUser = Depends(core.require_roles(*HR))):
    c = await db.review_cycles.find_one({"id": cid, "company_id": u.company_id}, {"_id": 0})
    if not c or c["status"] != "draft":
        raise HTTPException(409, "Only a draft cycle can be launched")
    q: Dict[str, Any] = {"company_id": u.company_id, "active": True, "role": {"$ne": "super_admin"}}
    if c["team_ids"]:
        q["team_id"] = {"$in": c["team_ids"]}
    people = await db.users.find(q, {"_id": 0, "password_hash": 0}).to_list(100000)
    made = 0
    for p in people:
        reviewer = p.get("supervisor_id")
        if not reviewer:
            others = [a for a in await policies.approvers_for(p) if a != p["id"]]
            reviewer = others[0] if others else None
        await db.reviews.insert_one({"id": core.gen_id(), "company_id": u.company_id, "cycle_id": cid, "user_id": p["id"],
                                     "reviewer_id": reviewer, "status": "awaiting_self", "self": None, "manager": None,
                                     "acknowledgement": None, "created_at": core.now_iso()})
        await core.notify(u.company_id, p["id"], "review", f"{c['name']}: your self-review is due {c['self_due']}")
        made += 1
    await db.review_cycles.update_one({"id": cid}, {"$set": {"status": "open", "launched_at": core.now_iso()}})
    await core.audit(u.company_id, "review_cycle_launched", u.user_id, None, None, None, {"cycle": cid, "people": made})
    return {"reviews": made}


@api.post("/review-cycles/{cid}/release")
async def release(cid: str, u: TokenUser = Depends(core.require_roles(*HR))):
    res = await db.review_cycles.update_one({"id": cid, "company_id": u.company_id, "status": "open"},
                                            {"$set": {"status": "released", "released_at": core.now_iso()}})
    if not res.modified_count:
        raise HTTPException(409, "Only an open cycle can be released")
    n = 0
    async for r in db.reviews.find({"cycle_id": cid, "status": "submitted"}, {"_id": 0, "user_id": 1}):
        await core.notify(u.company_id, r["user_id"], "review", "Your review is ready to read")
        n += 1
    await core.audit(u.company_id, "review_cycle_released", u.user_id, None, None, None, {"cycle": cid, "released": n})
    return {"released": n}


def _view(r: dict, c: dict, u: TokenUser) -> dict:
    """What this person may see of a review."""
    out = dict(r)
    is_owner = r["user_id"] == u.user_id
    if is_owner and u.role not in HR and c["status"] != "released":
        out["manager"] = None  # not until HR releases
    if not is_owner and r["status"] == "awaiting_self" and u.role not in HR:
        out["self"] = None
    return out


@api.get("/reviews")
async def list_reviews(cycle_id: Optional[str] = None, u: TokenUser = Depends(core.current_user)):
    """Mine, the ones I write as reviewer, and (HR) everyone's."""
    q: Dict[str, Any] = {"company_id": u.company_id}
    if cycle_id:
        q["cycle_id"] = cycle_id
    if u.role not in HR:
        q["$or"] = [{"user_id": u.user_id}, {"reviewer_id": u.user_id}]
    rows = await db.reviews.find(q, {"_id": 0}).to_list(10000)
    cycles = {c["id"]: c for c in await db.review_cycles.find({"company_id": u.company_id}, {"_id": 0}).to_list(100)}
    names = {x["id"]: x["name"] for x in await db.users.find({"company_id": u.company_id}, {"_id": 0, "id": 1, "name": 1}).to_list(100000)}
    out = []
    for r in rows:
        v = _view(r, cycles[r["cycle_id"]], u)
        v.update(user_name=names.get(r["user_id"], "?"), reviewer_name=names.get(r["reviewer_id"]),
                 cycle={k: cycles[r["cycle_id"]][k] for k in ("id", "name", "status", "self_due", "manager_due", "questions", "rating_labels",
                                                               "period_start", "period_end")})
        out.append(v)
    return sorted(out, key=lambda r: (r["cycle"]["name"], r["user_name"]))  # alphabetical, never by rating


async def _get(rid: str, u: TokenUser):
    r = await db.reviews.find_one({"id": rid, "company_id": u.company_id}, {"_id": 0})
    if not r or not (r["user_id"] == u.user_id or r["reviewer_id"] == u.user_id or u.role in HR):
        raise HTTPException(404, "Review not found")
    c = await db.review_cycles.find_one({"id": r["cycle_id"]}, {"_id": 0})
    return r, c


class AnswersIn(BaseModel):
    answers: Dict[str, str]
    rating: Optional[int] = None


def _clean_answers(c: dict, answers: Dict[str, str], side: str) -> Dict[str, str]:
    keys = {q["key"] for q in c["questions"] if q[f"for_{side}"]}
    if set(answers) - keys:
        raise HTTPException(400, "Unknown question")
    if not any(v.strip() for v in answers.values()):
        raise HTTPException(400, "Answer at least one question")
    return {k: v.strip()[:5000] for k, v in answers.items()}


@api.post("/reviews/{rid}/self")
async def submit_self(rid: str, body: AnswersIn, u: TokenUser = Depends(core.current_user)):
    r, c = await _get(rid, u)
    if r["user_id"] != u.user_id or c["status"] != "open" or r["status"] != "awaiting_self":
        raise HTTPException(409, "Self-review can't be submitted now")
    await db.reviews.update_one({"id": rid}, {"$set": {"self": {"answers": _clean_answers(c, body.answers, "self"),
                                                                "submitted_at": core.now_iso()}, "status": "awaiting_manager"}})
    if r["reviewer_id"]:
        await core.notify(u.company_id, r["reviewer_id"], "review", f"{c['name']}: a self-review is ready for you")
    return {"ok": True}


@api.post("/reviews/{rid}/manager")
async def submit_manager(rid: str, body: AnswersIn, u: TokenUser = Depends(core.current_user)):
    r, c = await _get(rid, u)
    if r["user_id"] == u.user_id or (r["reviewer_id"] != u.user_id and u.role not in HR):
        raise HTTPException(403, "Only the reviewer writes this")
    if c["status"] != "open" or r["status"] not in ("awaiting_manager", "submitted"):
        raise HTTPException(409, "The manager review opens once the self-review is in, and closes on release")
    if body.rating is None or not 1 <= body.rating <= len(c["rating_labels"]):
        raise HTTPException(400, f"Choose a rating from 1 to {len(c['rating_labels'])}")
    await db.reviews.update_one({"id": rid}, {"$set": {"manager": {"answers": _clean_answers(c, body.answers, "manager"),
                                                                   "rating": body.rating, "by": u.user_id, "submitted_at": core.now_iso()},
                                                       "status": "submitted"}})
    await core.audit(u.company_id, "review_submitted", u.user_id, r["user_id"], None, None, {"review": rid})
    return {"ok": True}


class AckIn(BaseModel):
    comment: Optional[str] = None


@api.post("/reviews/{rid}/acknowledge")
async def acknowledge(rid: str, body: AckIn, u: TokenUser = Depends(core.current_user)):
    r, c = await _get(rid, u)
    if r["user_id"] != u.user_id or c["status"] != "released" or r["status"] != "submitted":
        raise HTTPException(409, "Nothing to acknowledge yet")
    await db.reviews.update_one({"id": rid}, {"$set": {"status": "acknowledged", "acknowledgement": {
        "at": core.now_iso(), "comment": (body.comment or "")[:2000] or None}}})
    return {"ok": True}


async def evidence(company_id: str, user_id: str, start: str, end: str) -> Dict[str, Any]:
    """Facts from the review period. No judgement, no comparison with others."""
    te = await db.time_entries.find({"company_id": company_id, "user_id": user_id, "date": {"$gte": start, "$lte": end}},
                                    {"_id": 0, "minutes": 1, "billable": 1, "project_name": 1}).to_list(100000)
    by_project: Dict[str, float] = {}
    for e in te:
        k = e.get("project_name") or "No project"
        by_project[k] = by_project.get(k, 0) + (e.get("minutes") or 0) / 60
    done = await db.tasks.find({"company_id": company_id, "assigned_to_user_id": user_id, "status": "done",
                                "updated_at": {"$gte": start, "$lte": end + "T23:59:59"}}, {"_id": 0, "title": 1}).to_list(1000)
    ups = await db.daily_updates.find({"company_id": company_id, "user_id": user_id, "date": {"$gte": start, "$lte": end}},
                                      {"_id": 0, "blocker_text": 1}).to_list(5000)
    goals = await db.goals.find({"company_id": company_id, "user_id": user_id, "status": {"$ne": "dropped"}},
                                {"_id": 0, "title": 1, "progress": 1, "status": 1, "due": 1}).to_list(100)
    leave = await db.leaves.find({"company_id": company_id, "user_id": user_id, "status": "approved",
                                  "start_date": {"$lte": end}, "end_date": {"$gte": start}}, {"_id": 0, "days": 1}).to_list(500)
    return {"period": {"start": start, "end": end},
            "hours_logged": round(sum((e.get("minutes") or 0) for e in te) / 60, 1),
            "billable_hours": round(sum((e.get("minutes") or 0) for e in te if e.get("billable")) / 60, 1),
            "top_projects": [{"name": k, "hours": round(v, 1)} for k, v in sorted(by_project.items(), key=lambda x: -x[1])[:5]],
            "tasks_finished": len(done), "task_titles": [t["title"] for t in done[:15]],
            "daily_updates": len(ups), "blockers_reported": sum(1 for x in ups if x.get("blocker_text")),
            "goals": goals, "leave_days": sum(x.get("days") or 0 for x in leave)}


@api.get("/reviews/{rid}/evidence")
async def get_evidence(rid: str, u: TokenUser = Depends(core.current_user)):
    r, c = await _get(rid, u)
    return await evidence(u.company_id, r["user_id"], c["period_start"], c["period_end"])


@api.post("/reviews/{rid}/draft")
async def ai_draft(rid: str, u: TokenUser = Depends(core.current_user)):
    """A suggested manager review from the evidence. Returned for the reviewer to edit; nothing is saved."""
    r, c = await _get(rid, u)
    if r["user_id"] == u.user_id or (r["reviewer_id"] != u.user_id and u.role not in HR):
        raise HTTPException(403, "Only the reviewer can ask for a draft")
    if not ai._ensure_gemini():
        raise HTTPException(503, "AI isn't set up on this server — write the review directly")
    await advanced.consume_ai_quota(u.company_id, 1, u.user_id)
    ev = await evidence(u.company_id, r["user_id"], c["period_start"], c["period_end"])
    qs = [q for q in c["questions"] if q["for_manager"]]
    system = ("You help a manager draft a fair, specific performance review. Use ONLY the facts given; do not invent "
              "achievements or problems; never compare with other people; do not suggest a rating. Write in plain, kind, "
              "direct sentences. Reply with one short paragraph per question, each starting with the question key and a colon.")
    prompt = (f"Questions: {[(q['key'], q['label']) for q in qs]}\nFacts: {ev}\n"
              f"The person's self-review: {(r.get('self') or {}).get('answers')}")
    text = await asyncio.to_thread(ai._gemini_call, system, prompt)
    if not text:
        raise HTTPException(503, "AI isn't available right now — write the review directly")
    drafts: Dict[str, str] = {}
    current = None
    for line in text.splitlines():
        head = line.split(":", 1)
        if len(head) == 2 and head[0].strip() in {q["key"] for q in qs}:
            current = head[0].strip()
            drafts[current] = head[1].strip()
        elif current and line.strip():
            drafts[current] += " " + line.strip()
    return {"suggestions": drafts or {qs[0]["key"]: text}, "note": "A suggestion only — edit it, add your own view, then submit."}


async def _ensure_indexes():
    await db.reviews.create_index([("cycle_id", 1), ("user_id", 1)], unique=True)
    await db.goals.create_index([("company_id", 1), ("user_id", 1)])


core.STARTUP_HOOKS.append(_ensure_indexes)
