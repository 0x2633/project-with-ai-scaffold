# Module: security
.PHONY: security-scan

security-scan: ## Look for secrets, known vulnerabilities, and unsafe code
	@$(PYTHON) scripts/security_scan.py

VERIFY_NETWORK_CHECKS += security-scan
