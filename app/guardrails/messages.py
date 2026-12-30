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
    "unconfirmed": {
        "pt": "Não consegui confirmar essa informação em uma fonte confiável agora.",
        "en": "I couldn't confirm that information in a reliable source right now.",
        "es": "No pude confirmar esa información en una fuente confiable ahora.",
    },
    "partly_unconfirmed": {
        "pt": "Não consegui confirmar uma parte dos dados, por isso ela não está nesta resposta.",
        "en": "I couldn't confirm part of the data, so it is not in this answer.",
        "es": "No pude confirmar una parte de los datos, por eso no está en esta respuesta.",
    },
    "partly_unavailable": {
        "pt": "Não consegui consultar uma parte do que você pediu. Tente de novo em instantes.",
        "en": "I couldn't look up part of what you asked. Please try again shortly.",
        "es": "No pude consultar una parte de lo que pediste. Inténtalo de nuevo en breve.",
    },
    "offer_human": {
        "pt": "Se preferir, peça para falar com um atendente.",
        "en": "If you prefer, ask to speak to a human agent.",
        "es": "Si lo prefieres, pide hablar con un agente.",
    },
    "fraud_advice": {
        "pt": "O caso foi marcado como urgente. Por segurança, troque sua senha no aplicativo "
        "oficial e não compartilhe senhas nem códigos com ninguém.",
        "en": "The case is marked as urgent. For your safety, change your password in the official "
        "app and don't share passwords or codes with anyone.",
        "es": "El caso está marcado como urgente. Por seguridad, cambia tu contraseña en la "
        "aplicación oficial y no compartas contraseñas ni códigos con nadie.",
    },
    "with_human": {
        "pt": "Sua mensagem foi entregue ao atendente que está com o seu caso. A resposta chega "
        "nesta conversa. Protocolo: **{protocol}**.",
        "en": "Your message was delivered to the agent handling your case. The answer will arrive "
        "in this conversation. Protocol number: **{protocol}**.",
        "es": "Tu mensaje fue entregado al agente que lleva tu caso. La respuesta llegará en esta "
        "conversación. Número de protocolo: **{protocol}**.",
    },
    "handoff": {
        "pt": "Encaminhei seu caso para um atendente, que vai continuar o atendimento. "
        "Protocolo: **{protocol}**.",
        "en": "I've passed your case to a human agent, who will continue from here. "
        "Protocol number: **{protocol}**.",
        "es": "He derivado tu caso a un agente, que continuará la atención. "
        "Número de protocolo: **{protocol}**.",
    },
}
_MESSAGES["prompt_injection"] = _MESSAGES["unsafe"]


def text_for(key: str, language: str) -> str:
    return _MESSAGES[key][language]
