"""HarnessManager: the conversational Actor in the Actor-Compiler split.

Implements the deterministic helpers backing ``[Agent: HarnessManager]
<adc-harness-manager-agent-01>``. The conversational loop itself is a role
prompt at ``roles/harness_manager.md``; this package provides the Tools that
prompt invokes:

- ``contract_schema`` — DraftContract validation
- ``bridge``          — invoke_adc_compiler subprocess wrapper
- ``mutator``         — ContractMutationOnTypeMismatch rules
- ``triage``          — EscalationTriage rules
"""
