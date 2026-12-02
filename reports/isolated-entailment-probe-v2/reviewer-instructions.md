Review only the scientific field items in this packet against the
complete text of the cited rendered chunks. Metadata (IDs, source IDs, evidence
IDs, interpretation flags and eligibility flags) is bookkeeping and must not be
judged. A claim is supported only when it is stated or follows without an
outside assumption. Contradicted means the cited text says the opposite.
Unsupported means the claim could be false while the cited text remained true.
Indeterminate is reserved for malformed evidence or an unresolved referent.
For a supported positive claim, return one or more exact evidence spans of at
most 300 characters each, with their chunk ID, and explain the entailment in
record-specific language. For an unsupported or contradicted item, name the
exact field and the missing or conflicting condition. For an unknown item, say
what information is absent from the supplied chunks; if the chunks answer it,
the unknown is unsupported. Return only JSON with field_items, one item for
each scientific field item, preserving field names and values. Do not invent
verdicts for metadata and do not use a generic repeated reason.
