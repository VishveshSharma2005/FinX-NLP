"""Retrieval-augmented answering, in three lanes.

* **Lane 1 -- ingest** (:mod:`.ingest`, :mod:`.versioning`, :mod:`.chunk`,
  :mod:`.index`, :mod:`.pgvector_index`): parse, resolve the version, chunk,
  embed only unseen content hashes, store.
* **Lane 2 -- retrieve and gate** (:mod:`.retrieve`, :mod:`.gate`,
  :mod:`.coverage`, :mod:`.fallback`): applicability- and version-filtered
  hybrid search, then a single threshold deciding whether to answer at all.
* **Lane 3 -- generate and verify** (:mod:`.generate`, :mod:`.verify`): a
  prompt of numbered passages, then removal of every sentence its cited
  passage does not support.

Nothing in this package imports a vendor SDK or a concrete parser; providers,
parsers and the index arrive through :mod:`app.core.deps`.
"""
