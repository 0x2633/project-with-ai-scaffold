# Module: release (needs the security module)
.PHONY: security-gate changelog bump-major bump-minor bump-patch bump-build release-check release push-release

security-gate: ## Check that everything since the last release was security reviewed
	@$(PYTHON) scripts/check_security_gate.py

changelog: ## Preview the changelog entries of the next release
	@if command -v git-cliff >/dev/null 2>&1; then \
		git-cliff --unreleased --strip all; \
	else \
		npx --yes --prefer-offline git-cliff@2.14.2 --unreleased --strip all; \
	fi

# The gate runs again after verify: verify can take long enough for HEAD to move.
bump-major bump-minor bump-patch bump-build: security-gate verify ## Raise the version, write the changelog, commit, and tag
	@$(PYTHON) scripts/check_security_gate.py
	@$(PYTHON) scripts/bump_version.py $(patsubst bump-%,%,$@)

release-check: security-gate ## Everything that must hold before a release
	$(if $(strip $(RELEASE_CHECK_CMD)),$(RELEASE_CHECK_CMD),@echo "RELEASE_CHECK_CMD is empty in mk/project.mk: no project checks before release")
	@$(PYTHON) scripts/bump_version.py --check-tag

release: release-check verify ## Verify, publish, then push the release tag
	$(if $(strip $(RELEASE_CMD)),$(RELEASE_CMD),@echo "RELEASE_CMD is empty in mk/project.mk: only the tag is published")
	@$(MAKE) --no-print-directory push-release

push-release: security-gate ## Push the default branch and the one release tag at HEAD
	@$(PYTHON) scripts/bump_version.py --push
