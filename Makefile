.PHONY: up up-ollama down logs build test test-backend test-frontend verify-pwa lint seed psql shell \
	backup backup-status backup-verify backup-config backup-offsite restore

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

verify-pwa:     ## Real Chrome: installability, offline replay, layout at phone widths
	cd frontend && npm run verify:pwa

lint:
	cd backend && .venv/bin/ruff check app
	cd frontend && npx eslint .

seed:          ## Reseed demo data (DESTRUCTIVE: wipes the live database)
	@if [ -z "$(FORCE)" ]; then printf 'This DROPS every table in the live database. Type "seed" to continue: '; read ans; [ "$$ans" = "seed" ] || { echo aborted; exit 1; }; fi
	@echo "Taking a safety dump first (backups/)..."
	-docker compose exec -T backup /bin/sh /usr/local/bin/backup.sh --once
	docker compose stop backend
	docker exec pecunia-db-1 psql -U pecunia -d pecunia -c "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"
	docker compose start backend

# --- Backups -------------------------------------------------------------
# Nightly dumps run in the `backup` service; these targets drive it by hand.
backup:        ## Dump + verify the database now (→ ./backups/)
	docker compose exec -T backup /bin/sh /usr/local/bin/backup.sh --once

backup-status:	## Show the last successful dump
	@cat backups/status.json 2>/dev/null || echo "no backup yet"

backup-verify: ## Restore the newest dump twice (incl. a wiped DB) and compare
	./scripts/verify-backup.sh

backup-config: ## Encrypted copy of the secrets that live outside the DB
	./scripts/backup-config.sh

backup-offsite: ## rsync ./backups to BACKUP_REMOTE (second host over SSH)
	./scripts/backup-offsite.sh

restore:       ## Restore a dump: make restore FILE=backups/pecunia-....dump [YES=1]
	@test -n "$(FILE)" || { echo "usage: make restore FILE=backups/pecunia-....dump"; exit 1; }
	./scripts/restore.sh "$(FILE)" $(if $(filter 1,$(YES)),--yes,)

psql:
	docker exec -it pecunia-db-1 psql -U pecunia pecunia

shell:         ## Open a shell in the backend container
	docker exec -it pecunia-backend-1 sh
