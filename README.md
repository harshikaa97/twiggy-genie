# twiggy-genie
AI-powered food ordering platform with authenticated MCP tools, constraint-aware recommendations and safe conversational checkout.

## Local backend (PowerShell, Python 3.13)

From the repository root with the existing virtual environment:

```powershell
if (!(Test-Path .env)) { Copy-Item .env.example .env }
.\.venv\Scripts\python.exe -m pip install -r backend/requirements-dev.txt
Set-Location backend
..\.venv\Scripts\python.exe -m uvicorn app.main:app --no-access-log
```

Visit http://127.0.0.1:8000/health. No database or JWT signing key is needed for health. Settings resolve the root .env independently of the current directory; environment variables override it. Leave credentials out of source control.

For migrations, provision a local PostgreSQL database first and set DATABASE_URL in the root .env to its connection URL. In a separate PowerShell terminal from the repository root:

```powershell
Set-Location backend
..\.venv\Scripts\python.exe -m alembic upgrade head
```

To preview SQL without connecting, append `--sql`. Tests run offline. From the backend directory:

```powershell
..\.venv\Scripts\python.exe -m pytest
..\.venv\Scripts\ruff.exe check .
..\.venv\Scripts\ruff.exe format --check .
```

See [architecture and simulator policies](ARCHITECTURE.md). Authentication, seeding, commerce, MCP and agent implementations are outside this milestone.

## D1.3: load and verify the catalogue

Obtain the Twiggy Genie v1 dataset from the competition organizer or your authorized competition download. Extract the two canonical JSON files into this layout. Do not commit or redistribute the raw files pending confirmation of rights. CSV mirrors and sample intents are not seed inputs.

```text
repository root/
    dataset/
        restaurants.json
        dishes.json
    backend/
        scripts/
```

From the repository root in PowerShell:

```powershell
Set-Location backend
..\.venv\Scripts\python.exe -m scripts.seed_catalogue --dry-run
# Only after approving the configured database target and applying 0001_foundation:
..\.venv\Scripts\python.exe -m scripts.seed_catalogue
..\.venv\Scripts\python.exe -m scripts.verify_catalogue
```

Both commands accept `--dataset-dir PATH`. The default is relative to the repository, not the shell. Dry-run validates both complete files without opening a connection. Normal execution upserts restaurants then dishes by original ID and replaces only the incoming dishes' allergen links, in one transaction. Reruns converge without duplicate rows; absent restaurants and dishes are not deleted. The verifier compares every stored catalogue field and relationship to the source in a consistent database snapshot. Extra records are preserved by the seed but reported as differences; verification exits nonzero on differences or errors.

The v1 JSON contains **120 restaurants**, 20 each across six cities; **9** are closed. Of **3,000 dishes**, 2,032 are veg, 193 egg, 775 nonveg, and 768 are Jain-friendly. There are **3,133** distinct dish–allergen links and **875** dishes with explicit empty arrays. Empty means no known allergens in this synthetic catalogue; missing or null is invalid. Availability comes from `is_open`, not the hours string. Descriptions are stored verbatim as untrusted text and must not enter agent context.
