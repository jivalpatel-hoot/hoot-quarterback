The consent agent is deterministic and does not call a model. It wraps the consent_hook rules
(opt-outs, channel consent, quiet hours) so the quarterback can plan around them, and it can
recommend a channel change. The consent_hook still runs on every send regardless.
