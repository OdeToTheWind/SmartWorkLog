"""Vendor / operator commands (run on the server, with the backend's .env loaded).

  python manage.py set-plan <company_id> enterprise --until 2027-12-31 [--seats 400]
      Invoice-billed or Enterprise customers: set the plan and keep the workspace unlocked until a date.
  python manage.py extend-trial <company_id> --days 14
  python manage.py list-companies
  python manage.py seed-demo "Acme Demo" [--plan business] [--email you@company.com --password ...]
  python manage.py purge-company <company_id> --yes      (irreversible: deletes every record of the company)
"""
import argparse
import asyncio
from datetime import datetime, timedelta, timezone

import server as core  # loads .env and registers every module
from plans import ADDONS, PLANS


async def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("set-plan"); sp.add_argument("company_id"); sp.add_argument("plan", choices=list(PLANS))
    sp.add_argument("--until"); sp.add_argument("--seats", type=int)
    et = sub.add_parser("extend-trial"); et.add_argument("company_id"); et.add_argument("--days", type=int, default=14)
    sub.add_parser("list-companies")
    sd = sub.add_parser("seed-demo"); sd.add_argument("name"); sd.add_argument("--plan", default="business")
    sd.add_argument("--email"); sd.add_argument("--password")
    ad = sub.add_parser("set-addon"); ad.add_argument("company_id"); ad.add_argument("addon", choices=list(ADDONS))
    ad.add_argument("state", choices=["on", "off"])
    mp = sub.add_parser("make-partner"); mp.add_argument("company_id"); mp.add_argument("--max-clients", type=int)
    mp.add_argument("--off", action="store_true")
    pc = sub.add_parser("purge-company"); pc.add_argument("company_id"); pc.add_argument("--yes", action="store_true")
    a = p.parse_args(argv)
    db = core.db

    if a.cmd == "list-companies":
        async for c in db.companies.find({}, {"_id": 0, "id": 1, "name": 1, "plan": 1, "billing.status": 1, "demo": 1}):
            n = await db.users.count_documents({"company_id": c["id"], "active": True})
            print(f"{c['id']}  {c.get('plan', '-'):<10} {n:>4} users  {(c.get('billing') or {}).get('status', '-'):<10} "
                  f"{'[demo] ' if c.get('demo') else ''}{c.get('name')}")
        return
    if a.cmd == "seed-demo":
        import seed
        company, _ = await seed.seed_workspace(a.name, plan=a.plan, admin_email=a.email, password=a.password)
        print(f"created {company['id']} ({company['name']}); sign in as {a.email or 'the printed admin'}")
        admin = await db.users.find_one({"company_id": company["id"], "role": "super_admin"}, {"_id": 0, "email": 1})
        print(f"admin email: {admin['email']}" + ("" if a.password else "  (set a password with the app's reset flow or pass --password)"))
        return
    company = await db.companies.find_one({"id": a.company_id}, {"_id": 0})
    if not company:
        raise SystemExit(f"no company {a.company_id}")
    if a.cmd == "set-plan":
        upd = {"plan": a.plan}
        if a.until:
            upd["billing.override_until"] = datetime.fromisoformat(a.until).replace(tzinfo=timezone.utc).isoformat()
        if a.seats:
            upd["billing.seats"] = a.seats
        await db.companies.update_one({"id": a.company_id}, {"$set": upd})
        await core.audit(a.company_id, "plan_changed", "operator", None, None, {"plan": company.get("plan")}, upd)
        print(f"{company['name']}: {upd}")
    elif a.cmd == "extend-trial":
        until = datetime.now(timezone.utc) + timedelta(days=a.days)
        await db.companies.update_one({"id": a.company_id}, {"$set": {"trial_ends_at": until.isoformat()}})
        print(f"{company['name']}: trial until {until.date()}")
    elif a.cmd == "set-addon":
        op = "$addToSet" if a.state == "on" else "$pull"
        await db.companies.update_one({"id": a.company_id}, {op: {"addons": a.addon}})
        print(f"{company['name']}: {a.addon} add-on {a.state}")
    elif a.cmd == "make-partner":
        await db.companies.update_one({"id": a.company_id}, {"$set": {"partner": {"enabled": not a.off, "max_clients": a.max_clients}}})
        print(f"{company['name']}: white-label partner {'off' if a.off else 'on'}"
              + ("" if a.off or a.max_clients is None else f", up to {a.max_clients} clients"))
    elif a.cmd == "purge-company":
        if not a.yes:
            raise SystemExit("add --yes to delete every record of this company")
        import seed
        print(f"deleted {await seed.purge_company(a.company_id)} documents")


if __name__ == "__main__":
    asyncio.run(main())
