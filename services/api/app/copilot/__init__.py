"""AI Copilot (milestone 10): natural-language questions over the caller's own data.

The copilot never reads the database itself. Every fact comes from an allow-listed *tool*
(``tools.py``), and each tool calls an existing API endpoint in-process with the caller's own
session, so the routes' organization, site and role checks apply unchanged. The language
model (``llm.py``) only chooses tools and writes the answer; when no model is available the
same tools answer in a grounded fallback mode (``planner.py``).
"""
