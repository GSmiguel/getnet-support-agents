"""Fixed replies for paths where the model must not, or cannot, write the answer."""

CHANNELS = "4002-4000 / 4003-4000 (capitais), 0800-648-8000"

_MESSAGES = {
    "unsafe": {
        "pt": "Não posso ajudar com esse pedido. Se você tiver uma dúvida sobre produtos, vendas "
        "ou sua conta Getnet, estou à disposição.",
        "en": "I can't help with that request. If you have a question about Getnet products, your "
        "sales or your account, I'm happy to help.",
        "es": "No puedo ayudar con esa solicitud. Si tienes una duda sobre productos, ventas o tu "
        "cuenta Getnet, estoy a tu disposición.",
    },
    "out_of_scope": {
        "pt": "Esse assunto foge do que consigo fazer aqui. Posso ajudar com produtos e serviços "
        "da Getnet, suas vendas, recebimentos e maquininhas.",
        "en": "That's outside what I can do here. I can help with Getnet products and services, "
        "your sales, deposits and card machines.",
        "es": "Ese tema está fuera de lo que puedo hacer aquí. Puedo ayudar con productos y "
        "servicios de Getnet, tus ventas, depósitos y terminales.",
    },
    "unavailable": {
        "pt": f"Não consegui concluir sua solicitação agora. Tente novamente em instantes ou fale "
        f"com a Getnet: {CHANNELS}.",
        "en": f"I couldn't complete your request right now. Please try again shortly or contact "
        f"Getnet: {CHANNELS}.",
        "es": f"No pude completar tu solicitud ahora. Inténtalo de nuevo en breve o contacta a "
        f"Getnet: {CHANNELS}.",
    },
    "handoff": {
        "pt": "Encaminhei seu caso para um atendente. Seu protocolo é {protocol}.",
        "en": "I've passed your case to a human agent. Your protocol number is {protocol}.",
        "es": "He derivado tu caso a un agente. Tu número de protocolo es {protocol}.",
    },
}
_MESSAGES["prompt_injection"] = _MESSAGES["unsafe"]


def text_for(key: str, language: str) -> str:
    return _MESSAGES[key][language]
