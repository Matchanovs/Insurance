from .models import TelegramBot


def find_bot(pk):
    """The webhook has no logged-in user: the bot's secret address decides which company it belongs to."""
    return TelegramBot.all_tenants.filter(pk=pk, is_active=True, tenant__is_active=True).first()


def token_in_use(token_hash, except_pk) -> bool:
    """One bot can serve only one company; says nothing about which."""
    return TelegramBot.all_tenants.filter(token_hash=token_hash).exclude(pk=except_pk).exists()
