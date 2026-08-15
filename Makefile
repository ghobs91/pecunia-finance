.PHONY: up down logs build test test-backend test-frontend lint seed backup psql shell

up:            ## Start the full stack (db + backend + frontend)
	docker compose up -d

up-ollama:     ## Start everything including the local Ollama service
	docker compose --profile ollama up -d

down:          ## Stop the stack
	docker compose down

logs:          ## Tail backend logs
	docker compose logs -f backend

build:         ## Build the images
	docker compose build

test: test-backend test-frontend

test-backend:
	cd backend && .venv/bin/python -m pytest

test-frontend:
	cd frontend && npm test

lint:
	cd backend && .venv/bin/ruff check app
	cd frontend && npx eslint .

seed:          ## Reseed demo data (drops current DB contents)
	docker compose stop backend
	docker exec pecunia-db-1 psql -U pecunia -d pecunia -c "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"
	docker compose start backend

backup:        ## pg_dump the database to ./backups/
	mkdir -p backups
	docker exec pecunia-db-1 pg_dump -U pecunia pecunia | gzip > backups/pecunia-$$(date +%F-%H%M).sql.gz

psql:
	docker exec -it pecunia-db-1 psql -U pecunia pecunia

shell:         ## Open a shell in the backend container
	docker exec -it pecunia-backend-1 sh
