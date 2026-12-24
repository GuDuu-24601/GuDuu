# GuDuu integration notice

The files enumerated in provenance.json are unmodified upstream OpenMausBot files,
pinned to the stated Git commit and checked against its Git blob IDs when imported.
LICENSE and NOTICE are retained in full; references in NOTICE to other upstream
components do not mean those components are distributed here.

GuDuu-specific catalog and capability gating live in openmausbot_skills.py outside
this vendor directory. The four skill packages are installed as reference/instruction
packages. Required tools are reported separately. No upstream scripts or HTML are
executed by installation or by opening skill instructions. Templates are retained
as source assets; this import does not enable an HTML renderer, data engine, phone
connection, public hosting, schedules or a skill-writing tool.

The upstream manifest's empty requiredCapabilities assumes OpenMausBot's own core
tools. GuDuu additionally reports those missing core dependencies. The upstream
triggerTerms are retained as provenance, not installed as keyword routing rules.
