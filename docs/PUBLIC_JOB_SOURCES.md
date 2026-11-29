# Public job sources

JobPilot includes read-only public job-board adapters for Greenhouse, Lever and Ashby, exposed through the deployed FastAPI web API and the local sandbox dashboard.

## Important coverage limit

These endpoints are **per employer board**, not global search APIs. A board identifier must be configured for each employer (for example, the public board token/site name). An empty board directory means no jobs are discovered. JobPilot must not claim it searches every employer or every job on these platforms.

## Configure

Set this backend environment variable (in Codespaces, use a Codespaces secret or export it in the terminal; the value is configuration, not an API credential):

```bash
export JOBPILOT_ATS_BOARDS='{"greenhouse":["employer-board-token"],"lever":["employer-site-name"],"ashby":["employer-board-name"]}'
```

Use only board identifiers you have verified from the employer's official careers page. The API accepts at most 10 board identifiers per provider.

## Deployed web API

Set `JOBPILOT_ATS_BOARDS` in the Render (or other backend host) environment. The signed-in web workspace calls `GET /api/jobs`. This endpoint returns only public job listings and does not expose private candidate data. Results are cached for 60 seconds. The board configuration stays server-side and is never sent to the browser. The endpoint returns real listings from configured public boards only.

The separate local sandbox monitor also has a read-only listings endpoint for development; it is not required for the deployed website.

## Adapter interface

For direct Python use:

```python
from jobpilot.sources import search_configured_boards

result = search_configured_boards({
    "greenhouse": ["employer-board-token"],
    "lever": ["employer-site-name"],
    "ashby": ["employer-board-name"],
})
```

The result contains normalized job records, per-board status, isolated errors and an explicit coverage note. Descriptions and titles are untrusted display data; they must never be executed as instructions.

## Safety and application flow

- Only public, read-only GET endpoints are queried.
- No login, CAPTCHA, anti-bot bypass, scraping of private pages, or automatic application submission is implemented by these adapters.
- Preserve the employer's official application URL and let the candidate review and complete the application on the employer site.
- Respect each platform's terms, rate limits, and employer preferences. Public visibility does not automatically grant permission to redistribute job data.
- Add more ATS adapters only after verifying the current public endpoint and its terms independently.
