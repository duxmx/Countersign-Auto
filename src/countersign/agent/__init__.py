"""The agent: plans each request into proposed actions, and carries out the
ones a person approved (ADR-0001, ADR-0012).

It is deterministic code. A model's only part is extraction (M3); every
action is built from the risk policy's output and shown whole to the
reviewer, who approves exactly what will be sent.
"""
