# CLAUDE.md

## Project Description

Web platform for a real estate wholesaling business. It will eventually find distressed-property leads (tax delinquent, pre-foreclosure, probate) from county and provider data, manage those leads in a light CRM, show a dashboard of properties under contract, and include an ads manager.

## Tech Stack

- **Frontend / App**: Next.js (App Router), TypeScript, Tailwind CSS
- **Backend / Auth / Database**: Supabase
- **Hosting**: Vercel
- **Maps**: Mapbox
- **Scrapers (planned)**: Python + Playwright (in `/scrapers`)

## Conventions

- Never hardcode or commit secrets (`.env.local` and secret files must stay in `.gitignore`).
- Never expose any Supabase service role key to the browser.
- Commit after each working step with clear commit messages.
- Ask before adding major dependencies.
- Write tests for scrapers.

## Current Status

- **Phase 0 (Project setup and foundation)**: In progress.
  - Next.js App Router + TypeScript + Tailwind CSS scaffolded.
  - Supabase email/password auth + session middleware configured.
  - Routes `/`, `/login`, `/dashboard` implemented.
  - `/scrapers/README.md`, initial `profiles` migration, and `.env.local.example` added.
