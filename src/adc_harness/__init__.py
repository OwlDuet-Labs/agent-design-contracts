"""ADC Typed Harness — deterministic typed orchestrator for ADC contracts.

This package implements the harness specified in:

- contracts/harness/adc-harness-core-001.md   (foundations: ADTs, router, sandbox, state)
- contracts/harness/adc-harness-runtime-002.md (circuit-breakers, verifier, evaluator, orchestrator)
- contracts/harness/adc-harness-manager-004.md (Actor-Compiler split: HarnessManager + bridge)
- contracts/harness/adc-harness-dispatcher-005.md (CQRS Dispatcher and runtime adapters)
- contracts/harness/adc-harness-block-index-006.md (queryable block index)

The harness treats ADC blocks as Types and LLM-generated code as Proofs. It is
synchronous, hookless, and operates the git workspace as a Linear Type.
"""
