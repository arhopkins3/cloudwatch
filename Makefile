.PHONY: run dev backend frontend build test clean

run:            ## Build once and serve on http://127.0.0.1:8787
	./run.sh

dev:            ## Backend with autoreload + Vite dev server (http://localhost:5173)
	@trap 'kill 0' EXIT; \
	( cd backend && . .venv/bin/activate && CLOUDWATCH_DATA_DIR=$(PWD)/data uvicorn cloudwatch.main:app --reload --port 8787 ) & \
	( cd frontend && npm run dev ) & \
	wait

backend:        ## Install backend (editable) with dev deps
	python3 -m venv backend/.venv && . backend/.venv/bin/activate && pip install -e "./backend[dev]"

frontend:       ## Install frontend deps
	cd frontend && npm install

build:          ## Production build of the dashboard
	cd frontend && npm run build

test:           ## Backend unit tests + frontend typecheck
	cd backend && . .venv/bin/activate && python -m pytest -q
	cd frontend && npx tsc --noEmit

clean:
	rm -rf frontend/dist backend/.venv backend/**/__pycache__
