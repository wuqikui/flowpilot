"""FlowPilot offline evaluation framework (R7).

Suites
------
- ``intent``        — intent classification accuracy (no backends needed).
- ``rag_retrieval`` — hybrid retrieval quality: recall@k / MRR / refusal accuracy.
- ``agent_flow``    — end-to-end agent behaviour: intent, plan tools, verdicts,
                      HITL suspension, answer assertions.

Design
------
- Datasets are versioned JSON under ``evals/datasets/`` (golden sets).
- Targets are the *real* production code paths (app.rag.service / app.agent.graph),
  never test doubles — evals measure what ships.
- ``judge.py`` provides a ``Judge`` protocol: the deterministic RuleBasedJudge
  runs offline; an LLM-as-judge implementation (R3b) drops into the same seam.
- ``runner.py`` aggregates metrics, gates them against per-dataset thresholds
  (quality gates) and compares against ``reports/baseline.json`` (regression
  gates) — CI fails the build on regressions.
"""
