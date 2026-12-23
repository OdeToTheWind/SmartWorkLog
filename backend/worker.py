"""Background worker: runs the scheduled jobs outside the web servers (roadmap 2.0).

  python worker.py                 run the scheduler until stopped (Railway / Render "worker" service, systemd, Docker)
  python worker.py --list          show the jobs and their schedules
  python worker.py --run <job_id>  run one job now (for cron services or a manual re-run)

Use it with SCHEDULER_ENABLED=false on the web servers. Every firing takes a database lock, so even an extra
worker (or a web server with SCHEDULER_ENABLED=true) never runs the same job twice.
"""
import argparse
import asyncio
import signal

import server  # loads configuration and every module that registers jobs
from worklog import database, lifecycle
from worklog.config import log


async def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--list", action="store_true")
    p.add_argument("--run", metavar="JOB_ID")
    a = p.parse_args(argv)
    assert server.app  # all job-registering modules are loaded
    jobs = lifecycle.all_jobs()
    if a.list:
        for _, trig, job_id in jobs:
            print(f"{job_id:<22} {trig}")
        return
    await lifecycle.prepare()
    if a.run:
        match = [j for j in jobs if j[2] == a.run]
        if not match:
            raise SystemExit(f"unknown job {a.run}; see --list")
        await lifecycle._locked(match[0][0], a.run)()
        return
    sched = lifecycle.build_scheduler()
    sched.start()
    log.info(f"worker started with {len(jobs)} jobs: {', '.join(j[2] for j in jobs)}")
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # Windows
            pass
    await stop.wait()
    sched.shutdown(wait=False)
    database.client.close()


if __name__ == "__main__":
    asyncio.run(main())
