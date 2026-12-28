# Module: sprint
.PHONY: checklist checklist-check

checklist: ## Regenerate the list of things a person has to check
	@$(PYTHON) scripts/gen_checklist.py

checklist-check:
	@$(PYTHON) scripts/gen_checklist.py --check

VERIFY_CHECKS += checklist-check
