"""Thin integration layer between the web UI and the team's existing Python code.

Every module here *calls* the real implementations (schemas.py, workflow.py,
graph_builder.py, attack_path.py). None of them re-implements discovery,
graph construction, path finding, scoring or the what-if modifier.
"""
