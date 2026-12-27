"""Broker registry adapter (M4a).

Links M3 broker registry records (with documented opt-out/removal
channels) to discovery findings. A registry record is a sourced fact —
it proves the broker exists and lists a removal channel; it does NOT
prove the user's information is held there. Confidence is therefore
``sourced``, never ``verified`` or ``corroborated``.
"""

from core.models import Broker

from . import FindingDraft

EMAIL_LIKE = ("@",)


class BrokerRegistryAdapter:
    name = "broker-registry"
    source_type = "people_search"

    def run(self, identifier_value):
        drafts = []
        normalized = identifier_value.strip().lower()
        for broker in Broker.objects.filter(status="active"):
            match_value = None
            evidence = None
            # Match against broker name/opt-out URL only — never assume
            # the broker holds the user's data.
            if (
                broker.name.lower() in normalized
                or normalized in broker.name.lower()
            ):
                match_value = broker.name
                evidence = (
                    f"Broker '{broker.name}' appears in the registry with a "
                    f"documented removal channel. This does not confirm the "
                    f"broker holds the user's data."
                )
            elif any(
                ch.get("channel") == "email"
                and ch.get("value", "").lower() in normalized
                for ch in broker.submission_channels or []
            ):
                match_value = broker.opt_out_url or broker.name
                evidence = (
                    f"Broker '{broker.name}' has a documented email opt-out "
                    f"channel. Registry fact only — not a data-holding match."
                )
            if match_value:
                drafts.append(
                    FindingDraft(
                        source=self.name,
                        source_type=self.source_type,
                        identifier_matched=identifier_value,
                        match_value=match_value,
                        confidence="sourced",
                        evidence=evidence,
                        source_url=broker.opt_out_url or "",
                    )
                )
        return drafts
