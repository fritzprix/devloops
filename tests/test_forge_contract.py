#!/usr/bin/env python3
"""Run the forge contract suite against the in-memory FakeForge."""


from tests.forge_contract import FakeForge, ForgeContract  # noqa: E402


class TestFakeForgeContract(ForgeContract):
    def make_forge(self):
        return FakeForge()

    def auth_failure_forge(self):
        return FakeForge(auth_ok=False)
