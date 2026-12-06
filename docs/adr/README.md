# Architecture decision records

MADR-style, numbered, append-only. A changed decision gets a **new** ADR whose header says
`Supersedes: ADR-XXXX`; the old ADR's status line is updated to `superseded by ADR-YYYY` (the only edit
ever made to an accepted ADR). Spec §0 requires ADRs for storage ownership, execution semantics, security,
model contract, graph schema and milestones.

| ADR | Title | Status |
|---|---|---|
| [0001](0001-stack-and-single-process.md) | Stack, single owning process, same-origin React UI | accepted |
| [0002](0002-model-contract-and-agent-persistence.md) | Model contract: BrokeredModel, output modes, conversation snapshots | accepted |
| [0003](0003-graph-schema-concrete-rel-tables.md) | Graph schema: concrete rel table per endpoint pair | accepted |
| [0004](0004-cross-store-publication.md) | Cross-store publication: intents, receipts, reconciliation | accepted |
| [0005](0005-analysis-runner-isolation.md) | Generated analysis: PEP 723 under bubblewrap, no unsandboxed fallback | accepted |
| [0006](0006-local-web-surface-security.md) | Local web surface: Host allowlist, JSON-only writes, strict CSP | accepted |
| [0007](0007-blind-review-then-reconciliation.md) | Evidence-change review: blind review, then informed reconciliation publishes | accepted |
| [0008](0008-trusted-identity-proxy.md) | Trusted identity proxy for network access (amends 0006) | accepted |
| [0009](0009-live-medgemma-settings.md) | Live MedGemma 2: reasoning off, native JSON schema | superseded by 0010 |
| [0010](0010-thinking-on-configurable-reasoning.md) | MedGemma thinking on; reasoning effort adjustable at runtime | accepted |
| [0011](0011-online-backup-endpoint.md) | Online backup endpoint with bearer token (amends 0008) | accepted |
| [0012](0012-personal-workspaces-for-real-records.md) | Personal workspaces are the only home for real records | accepted |
| [0013](0013-aide-ui.md) | Aide: the UI is organised around what the owner needs, not system objects | accepted |
