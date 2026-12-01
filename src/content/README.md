# content

Per-account content the quarterback reads at runtime. Everything under `example` is fictional
and exists so tests and local runs work. Real libraries replace these files per account.

- `accounts/<account_id>.yaml`: account config (review mode default, PHI terms, copay programs,
  financing, safe holding message, escalation roles)
- `claims/<account_id>.yaml`: the approved claim library. Each claim has `id`, `text`,
  `required_safety_info`, `allowed_contexts`
- `doctors/<doctor_id>.yaml`: doctor profile (name, specialty, speaking style, avatar id)

Patient-facing text in these files must not contain em or en dashes. Use colons.
