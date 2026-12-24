---
name: guduu-artifacts
description: Create, read and revise task documents while preserving previous versions.
---

Call `guduu.artifacts.list` to discover accessible saved documents; follow next_offset
until you have the needed document. Call `guduu.artifacts.read` for its actual content,
ID and SHA-256. Read further pages rather than treating a preview as the whole file.

Use `guduu.artifacts.write` for a new Markdown document. Supply its text in the outer
decision's content field and a meaningful title in arguments. For a targeted edit use
`guduu.artifacts.patch` with the exact source ID, sha256 and unique `before` substring;
put the replacement in content. For longer documents use `guduu.artifacts.append` to
append a section to the verified version. Each write creates a new immutable version;
use the returned ID and hash for the next edit. Never guess hashes or overwrite old
versions. Ambiguous matches and stale hashes fail without changing the document.

Make deliverables coherent, not a collection of repeated drafts. Keep unrelated
sections unchanged when requirements change. List and read the final versions before
claiming that the whole package is complete. Tool receipts and skill instructions
are not user deliverables. The runtime preserves them separately from document kind.

Each saved document is limited to 10,000 characters. Split larger work into named
parts and supply an index; do not silently cut text. PDF, DOCX, XLSX and external
publication are not exposed by this task tool set. Do not claim to have used them.
