"""Read-only runtime diagnostics; never send messages or inspect their content."""

import os
import time

from core.persistence import config, get_channel_id


def runtime_diagnostics(bot):
    """Return prerequisites, not a claim of end-to-end delivery."""
    lines = []
    issues = []
    # is_ready() can remain true while discord.py is reconnecting.
    websocket = getattr(bot, 'ws', None)
    connected = (bot.is_ready() and not bot.is_closed()
                 and websocket is not None and websocket.open)
    lines.append(f'Gateway: {"conectado" if connected else "no conectado"}')
    if not connected:
        issues.append('gateway no conectado')

    try:
        channel_id = get_channel_id()
    except (ValueError, TypeError):
        channel_id = None
        issues.append('DISCORD_CHANNEL_ID inválido')
    source = 'DISCORD_CHANNEL_ID' if os.getenv('DISCORD_CHANNEL_ID') else 'config.json'
    if not channel_id:
        lines.append('Notificaciones: sin canal; configurar DISCORD_CHANNEL_ID o !setchannel')
        issues.append('notificaciones sin canal')
    else:
        lines.append(f'Canal notificaciones: {channel_id} ({source})')
        channel = bot.get_channel(channel_id)
        if channel is None:
            issues.append('canal fuera de caché: comprobar ID y acceso con !test')
        elif not getattr(channel, 'guild', None) or channel.guild.me is None:
            issues.append('no se pudo comprobar la membresía del bot en el canal')
        else:
            permissions = channel.permissions_for(channel.guild.me)
            if not permissions.view_channel:
                issues.append('falta permiso Ver canal')
            can_send = (permissions.send_messages_in_threads if getattr(channel, 'parent_id', None)
                        else permissions.send_messages)
            if not can_send:
                issues.append('falta permiso Enviar mensajes')

    lines.append(f'Notificaciones habilitadas: juegos={bool(config.get("notify_games", True))}, '
                 f'voz={bool(config.get("notify_voice", True))}')
    for intent in ('presences', 'members', 'voice_states', 'message_content'):
        if not getattr(bot.intents, intent, False):
            issues.append(f'intent {intent} deshabilitado en el cliente')
    events = bot.get_cog('Events')
    if events is None:
        issues.append('Events no cargado')
    else:
        counts = getattr(events, 'event_counts', {})
        last_seen = getattr(events, 'last_event_at', {})
        parts = []
        for kind in ('presence', 'voice', 'message'):
            age = (f'{max(0, int(time.monotonic() - last_seen[kind]))}s'
                   if kind in last_seen else 'ninguno desde arranque')
            parts.append(f'{kind}={counts.get(kind, 0)} (último: {age})')
        lines.append('Eventos procesados: ' + ', '.join(parts))
    if os.getenv('AI_ENABLED', 'false').lower() == 'true':
        if bot.get_cog('Asistente') is None:
            issues.append('AI_ENABLED=true pero Asistente no cargado')
    else:
        lines.append('Asistente: deshabilitado (AI_ENABLED no es true)')
    lines.extend(f'ADVERTENCIA: {issue}' for issue in issues)
    if not issues:
        lines.append('Prerrequisitos OK; envío no comprobado. Usar !test.')
    return lines, issues
