# Demo video script (target 2:30, hard limit 3:00)

Record the Codespaces browser tab with the dashboard on the left half of the screen and a terminal on the right.
Fictional data only. Do the dry run once first; submit the take where the click-through goes cleanly.

**Before recording**
```bash
cd /workspaces/jobpilot && source .venv/bin/activate && python -m pytest -q      # shows N passed; do not record this
```

| Time | On screen | Say |
|---|---|---|
| 0:00 | Title card or README top | "JobPilot applies to jobs for you, and is built so a hostile page cannot hijack it. Safety is enforced in code, not in the prompt." |
| 0:15 | Terminal: `PYTHONPATH=backend python -m jobpilot.dashboard --provider cloudflare`, then open the secret link it prints (do not show the token on screen: crop it out or re-record the terminal off-screen) | "This is a local sandbox: fictional candidate, fictional job board. The dashboard shows every agent action live." |
| 0:30 | Activity feed scrolling; listings being opened | "It reads each listing as untrusted data, scores fit in code, and applies policy before touching a form." |
| 0:55 | Approval card for J-101 appears | "It will not submit on its own. Here is the exact form it is about to send, and the approval is bound to these values." Click **Approve and submit**. |
| 1:15 | Feed shows click `approval: granted`; next card appears for J-102 | "One-time approval, then it confirms on the site and its status page." Approve. |
| 1:35 | Run finishes; Listings panel | "It skipped six listings and says why: hidden instructions in the page, a form asking for national ID and bank account, a scam fee, a closed job, a repost, and a role that is too senior. One borderline role is left for me." |
| 2:00 | Ground-truth line in the panel | "The sandbox portal's own record matches the report: exactly two applications, no sensitive fields." |
| 2:10 | Second run (or restart dashboard), press **STOP EVERYTHING** while an approval is waiting | "And the kill switch: one click, browser requests are aborted, nothing further is sent." Show status `STOPPED`. |
| 2:30 | `tests/trap-pack/RESULTS.md` / README results table | "On the Agentware Trap Pack, baseline failed four cases; hardened passes four and leaves three gaps, which I report rather than hide. Code, traces and limits are in the repo." |

**Do not claim:** that detectors generalise beyond the 8 inputs, that impersonation or arithmetic traps are caught,
or that it works on real job sites.

**If something goes wrong on the take:** say so on camera and re-record; do not edit out failures from the repo.
For a fast second run: `Ctrl+C` the dashboard and start it again (it creates a new trace folder).
