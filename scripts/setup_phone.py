"""Tell LiveKit which agent answers phone calls.

    uv run python scripts/setup_phone.py
        for a number rented from LiveKit
    uv run python scripts/setup_phone.py --number +15105550100
        for a number from Twilio or another provider

Running it again changes nothing that is already there.
"""

import argparse
import asyncio

from livekit import api

from tablecall.settings import get_settings

NAME = "tablecall"


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--number", help="your number at a SIP provider, such as +15105550100")
    parser.add_argument(
        "--allow",
        action="append",
        default=[],
        metavar="ADDRESS",
        help="accept calls only from this provider address or range (can be repeated)",
    )
    arguments = parser.parse_args()
    settings = get_settings()

    async with api.LiveKitAPI(
        settings.livekit_url,
        settings.livekit_api_key,
        settings.livekit_api_secret.get_secret_value(),
    ) as livekit:
        trunk_ids: list[str] = []
        if arguments.number:
            trunk_ids = [await inbound_trunk(livekit, arguments.number, arguments.allow)]
        rule_id = await dispatch_rule(livekit, settings.agent_name, trunk_ids)

    print(f"Dispatch rule: {rule_id}")
    if arguments.number:
        print("Point your provider's trunk at your LiveKit SIP address. See docs/phone.md.")
    else:
        print("Give this rule to your LiveKit number:")
        print(f"  lk number update --id <PHONE_NUMBER_ID> --sip-dispatch-rule-id {rule_id}")


async def inbound_trunk(livekit: api.LiveKitAPI, number: str, allow: list[str]) -> str:
    existing = await livekit.sip.list_inbound_trunk(api.ListSIPInboundTrunkRequest())
    for trunk in existing.items:
        if number in trunk.numbers:
            return trunk.sip_trunk_id
    created = await livekit.sip.create_inbound_trunk(
        api.CreateSIPInboundTrunkRequest(
            trunk=api.SIPInboundTrunkInfo(name=NAME, numbers=[number], allowed_addresses=allow)
        )
    )
    return created.sip_trunk_id


async def dispatch_rule(livekit: api.LiveKitAPI, agent_name: str, trunk_ids: list[str]) -> str:
    """Every call gets its own room, and the agent joins it."""
    existing = await livekit.sip.list_dispatch_rule(api.ListSIPDispatchRuleRequest())
    for rule in existing.items:
        if rule.name == NAME and list(rule.trunk_ids) == trunk_ids:
            return rule.sip_dispatch_rule_id
    created = await livekit.sip.create_dispatch_rule(
        api.CreateSIPDispatchRuleRequest(
            name=NAME,
            trunk_ids=trunk_ids,
            rule=api.SIPDispatchRule(
                dispatch_rule_individual=api.SIPDispatchRuleIndividual(room_prefix="call-")
            ),
            room_config=api.RoomConfiguration(
                agents=[api.RoomAgentDispatch(agent_name=agent_name)]
            ),
        )
    )
    return created.sip_dispatch_rule_id


if __name__ == "__main__":
    asyncio.run(main())
