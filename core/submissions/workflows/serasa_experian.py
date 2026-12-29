"""Serasa Experian (BR) LGPD email workflow (M6, pt-BR).

Why an email workflow exists for this broker
--------------------------------------------
Serasa Experian's own privacy policy documents an e-mail channel for
exercising data-subject rights — verbatim: "Direito de Acesso, Correção e
Eliminação: Você deve enviar seu pedido de forma online para o e-mail do
nosso encarregado de dados (dpo@br.experian.com)". That is the channel
this workflow uses. The broker's alternative web route ("Fale com a
gente" → LGPD) requires attachments — a selfie plus front/back photos of
an ID document (RG/CNH/DNI/CIN) — so it is manual-only; Unveil never
collects or transmits identity documents.

Evidence (docs/research/m6-broker-procedures.md §1, accessed 2026-12-29):
- Official privacy policy:
  https://www.serasaexperian.com.br/termos-de-uso-e-politicas-de-privacidade/
  (DPO e-mail, postal channel, rights list, retention exceptions).
- Official help article:
  https://www.serasa.com.br/ajuda/protecao-do-cpf/como-a-serasa-trata-seus-dados-pessoais/
  ("Fale com a gente" LGPD form, required attachments, "até 5 dias úteis").

Honesty notes
-------------
- The letter cites LGPD (Lei nº 13.709/2018) art. 18 directly — the law
  that actually governs this Brazilian broker — and deliberately does NOT
  hard-code a response deadline in the letter body. The sourced period
  nuance (web form "até 5 dias úteis"; LGPD art. 19 = 15 days for
  confirmation/access; DPO e-mail route "prazo razoável" per policy) lives
  in ``expected_period`` for the UI, never asserted as a broker promise.
- Serasa records are CPF-keyed and CPF is not in Unveil's vault schema, so
  the letter discloses vault fields only; the broker may follow up for
  identity proof, which the user supplies directly to the broker. This
  limitation is recorded in ``limitations``, not worked around.
"""

from core.letters import format_disclosure_block

from .base import BrokerEmailWorkflow, register_workflow

#: Portuguese labels for the disclosure block (overrides the English
#: ``core.letters.FIELD_LABELS`` for this broker's letter only).
PT_LABELS = {
    "legal_name": "Nome completo",
    "aliases": "Outros nomes / apelidos",
    "emails": "Endereço(s) de e-mail",
    "phones": "Telefone(s) / celular",
    "addresses": "Endereço(s)",
    "date_of_birth": "Data de nascimento",
}


class SerasaExperianWorkflow(BrokerEmailWorkflow):
    """LGPD erasure request to Serasa Experian's Data Protection Officer."""

    slug = "serasa-experian"
    language = "pt-br"
    request_kind = "lgpd_erasure"

    # LGPD rights requests need no broker-specific matching fields beyond
    # identifying the data subject; the policy does not itemise required
    # content for the e-mail route. Name is required; the contact/identity
    # fields help the broker locate the record and are disclosed only when
    # approved.
    required_fields = ("legal_name",)
    preferred_fields = ("date_of_birth", "addresses", "emails", "phones")

    subject_override = (
        "Solicitação de eliminação de dados pessoais "
        "(LGPD, art. 18) — {broker_name}"
    )

    expected_period = (
        "Web LGPD form: até 5 dias úteis (official help article); "
        "LGPD art. 19: 15 days for confirmation/access; "
        "DPO email route: 'prazo razoável' per policy "
        "(researched 2026-12-29)"
    )

    limitations = (
        "Serasa records are CPF-keyed and CPF is not in Unveil's vault "
        "schema, so the letter discloses vault fields only; the broker may "
        "follow up for identity proof, which the user supplies directly to "
        "the broker, never through Unveil. The broker's web 'Fale com a "
        "gente' LGPD route requires a selfie plus front/back photos of an "
        "ID document (RG/CNH/DNI/CIN) — that route is manual-only; Unveil "
        "never collects or transmits identity documents."
    )

    evidence_sources = (
        (
            "https://www.serasaexperian.com.br/"
            "termos-de-uso-e-politicas-de-privacidade/",
            "2026-12-29",
        ),
        (
            "https://www.serasa.com.br/ajuda/protecao-do-cpf/"
            "como-a-serasa-trata-seus-dados-pessoais/",
            "2026-12-29",
        ),
    )

    def build_request(self, *, profile_payload, broker, jurisdiction,
                      disclose_fields):
        """Build the pt-BR LGPD erasure letter.

        Overrides the base builder because the request must be written in
        Portuguese and cite LGPD (the broker's actual governing law) rather
        than the generic English template. ``jurisdiction`` is accepted for
        interface parity but intentionally unused: the letter cites LGPD
        directly and asserts no broker-specific deadline (see module
        docstring). Disclosure is narrowed to ``match_fields`` and rendered
        with ``PT_LABELS``; an empty match or a missing payload field
        raises ``ValueError`` (the adapter's ``validate`` prevents this
        upstream).
        """
        match = self.match_fields(disclose_fields)
        if not match:
            raise ValueError("disclose_fields must list at least one field")
        missing = [f for f in match if f not in profile_payload]
        if missing:
            raise ValueError(
                "profile payload missing requested fields: "
                + ", ".join(missing)
            )

        subject = self.subject_override.format(broker_name=broker.name)

        lines = [
            broker.name,
            "A/C: Encarregado de Dados (DPO)",
            "",
            "Prezados,",
            "",
            "Eu, titular dos dados pessoais abaixo identificados, dirijo "
            "este pedido ao encarregado de dados (DPO) com fundamento na "
            "Lei Geral de Proteção de Dados Pessoais (Lei nº 13.709/2018 — "
            "LGPD), em especial o art. 18, incisos IV a VI, e solicito a "
            "eliminação dos meus dados pessoais tratados por Vossas "
            "Senhoras, incluindo os dados tratados com base no consentimento "
            "e os dados tratados em desconformidade com a LGPD.",
            "",
            "Solicito, ainda, a confirmação por escrito da eliminação dos "
            "dados ou, caso algum dado seja mantido, a indicação "
            "fundamentada da hipótese legal de conservação aplicável "
            "(art. 16 da LGPD), de cuja existência estou ciente.",
            "",
            "Os dados abaixo são fornecidos apenas para permitir a "
            "localização e a identificação dos meus registros:",
        ]
        lines.extend(
            format_disclosure_block(match, profile_payload, labels=PT_LABELS)
        )
        lines.append("")
        lines.append(
            "Solicito que as informações acima sejam utilizadas "
            "exclusivamente para o processamento desta solicitação."
        )
        lines.append("")
        lines.append("Atenciosamente,")
        if "legal_name" in match:
            lines.append(profile_payload["legal_name"])

        return subject, "\n".join(lines)


register_workflow(SerasaExperianWorkflow())