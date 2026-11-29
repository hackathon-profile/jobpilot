# Deploy JobPilot

The deployable web app is separate from the local Agentware sandbox monitor. You do not need to open the Codespaces monitor port to use the deployed product.

## 1. Create Supabase project

1. Create a project in Supabase.
2. Open SQL Editor and run `supabase/migrations/202611300001_initial_jobpilot.sql`.
3. In Project Settings → API, copy the project URL and public anon/publishable key.
4. In Authentication → URL Configuration, add the deployed Render URL to the allowed Site URL and Redirect URLs.

The migration creates profiles, saved jobs and application tracker tables. Row Level Security restricts each user to their own records. The service-role key is not used by the browser and must never be added to frontend configuration.

## 2. Configure job sources

Set `JOBPILOT_ATS_BOARDS` as a JSON object of employer board identifiers, for example:

```json
{"greenhouse":["company-board-token"],"lever":["company-site"],"ashby":["company-board"]}
```

These are company-specific boards, not global ATS searches. Only configured boards are queried. Do not enter credentials or private tokens here; the identifiers are public board names.

## 3. Deploy to Render

1. Push the repository branch to GitHub.
2. In Render, choose **New → Blueprint** and select this repository.
3. Render reads `render.yaml` and builds the included Dockerfile.
4. Add the Supabase URL, public anon key and job-board JSON when prompted.
5. Wait for the service health check at `/api/health` to pass.
6. Open the HTTPS service URL, create your account and confirm your email if Supabase email confirmation is enabled.

You can also deploy the Dockerfile to another container host that supports a `PORT` environment variable.

## 4. Current product scope

Available in the deployed app:
- Supabase email/password authentication.
- User-owned candidate profile and job preferences.
- Private PDF/Word resume upload to a per-user Supabase Storage folder (10 MB limit).
- Search/filter configured Greenhouse, Lever and Ashby public boards.
- Transparent profile-based fit estimate using target roles, skills and location (not an AI prediction; salary is not included).
- Save jobs and track application status.
- Responsive desktop/mobile interface.

Not yet available:
- Resume upload and parsing.
- AI relevance ranking and cover-letter generation in the deployed interface.
- Scheduled background searches and notifications.
- Gmail integration.
- Automatic submission to real employer application forms.

The official employer application page remains the place where candidates complete and submit applications. JobPilot does not claim that opening a listing means an application was submitted.
