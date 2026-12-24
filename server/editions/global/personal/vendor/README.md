# Vendored personal runtime assets

`openmausbot/` contains four reference/instruction skill packages imported from
`milind-soni/OpenMausBot` at commit
`f55d45c6e0764ec78e5ba8b0427150656dc94c92`, under Apache-2.0 as recorded in its
`provenance.json`. The full upstream LICENSE and NOTICE remain beside the files;
provenance records each imported file hash and lists no upstream modifications.
`GUDUU-INTEGRATION.md` describes the bounded integration.

Production packaging: the canonical personal API Dockerfiles copy this vendor
directory. `guduu_personal/catalog/openmausbot_skills.py` reads the manifests and
skill instructions. Included HTML is retained source/template data; installing
or reading a skill does not execute it or enable external tools. GuDuu reports
missing tool capabilities separately. This records source/package participation,
not deployment or live acceptance. Do not remove these assets as historical junk.

No nanoMuse source is vendored here. Historical upstream provenance remains in
`../upstream.json`; moving directories does not remove any historical obligations.
