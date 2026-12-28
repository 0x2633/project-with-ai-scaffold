# Module: github
.PHONY: roadmap labels

roadmap: ## Regenerate docs/ROADMAP.md from task files and GitHub issues
	@$(PYTHON) scripts/gen_roadmap.py

labels: ## Show which labels GitHub is missing (add them: python3 scripts/sync_labels.py --apply)
	@$(PYTHON) scripts/sync_labels.py
