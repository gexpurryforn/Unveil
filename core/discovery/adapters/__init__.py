class FindingDraft:
    """Plain draft of a discovery finding before persistence."""

    def __init__(
        self,
        source,
        source_type,
        identifier_matched,
        match_value,
        confidence,
        evidence,
        source_url,
    ):
        self.source = source
        self.source_type = source_type
        self.identifier_matched = identifier_matched
        self.match_value = match_value
        self.confidence = confidence
        self.evidence = evidence
        self.source_url = source_url
