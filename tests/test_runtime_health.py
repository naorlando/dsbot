import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord

from cogs.config import ConfigCog
from cogs.events import EventsCog
from core.health_check import SessionHealthCheck
from core.helpers import send_notification
from core.runtime_health import runtime_diagnostics


def runtime_bot():
    permissions = SimpleNamespace(view_channel=True, send_messages=True,
                                  send_messages_in_threads=True)
    channel = SimpleNamespace(guild=SimpleNamespace(me=object()),
                              permissions_for=Mock(return_value=permissions),
                              send=AsyncMock(return_value=object()))
    events = SimpleNamespace(event_counts={'presence': 2, 'voice': 1, 'message': 3},
                             last_event_at={'presence': 90})
    bot = SimpleNamespace(user=SimpleNamespace(id=1),
                          is_ready=lambda: True, is_closed=lambda: False,
                          ws=SimpleNamespace(open=True),
                          intents=discord.Intents.all(),
                          get_channel=Mock(return_value=channel),
                          fetch_channel=AsyncMock(return_value=channel),
                          get_cog=lambda name: events if name == 'Events' else None)
    return bot, channel, permissions


class RuntimeDiagnosticTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {'AI_ENABLED': 'false'}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        channel = patch('core.runtime_health.get_channel_id', return_value=123)
        channel.start()
        self.addCleanup(channel.stop)
        self.bot, self.channel, self.permissions = runtime_bot()

    def test_prerequisites_never_claim_successful_delivery(self):
        with patch('core.runtime_health.time.monotonic', return_value=100):
            lines, issues = runtime_diagnostics(self.bot)
        self.assertEqual(issues, [])
        self.assertIn('envío no comprobado', '\n'.join(lines))
        self.assertIn('presence=2 (último: 10s)', '\n'.join(lines))
        self.assertIn('voice=1 (último: ninguno desde arranque)', '\n'.join(lines))
        self.channel.send.assert_not_awaited()
        self.bot.fetch_channel.assert_not_awaited()

    def test_no_channel_does_not_use_ai_channel_as_fallback(self):
        with patch.dict(os.environ, {'AI_CHANNEL_ID': '456'}), \
             patch('core.runtime_health.get_channel_id', return_value=None):
            lines, issues = runtime_diagnostics(self.bot)
        self.assertIn('notificaciones sin canal', issues)
        self.assertNotIn('456', '\n'.join(lines))

    def test_invalid_channel_is_actionable(self):
        with patch('core.runtime_health.get_channel_id', side_effect=ValueError):
            _, issues = runtime_diagnostics(self.bot)
        self.assertIn('DISCORD_CHANNEL_ID inválido', issues)

    def test_disconnected_gateway(self):
        self.bot.is_ready = lambda: False
        _, issues = runtime_diagnostics(self.bot)
        self.assertIn('gateway no conectado', issues)

    def test_ready_cache_does_not_hide_closed_websocket(self):
        self.bot.ws.open = False
        _, issues = runtime_diagnostics(self.bot)
        self.assertIn('gateway no conectado', issues)

    def test_missing_cached_channel_is_not_called_confirmed_forbidden(self):
        self.bot.get_channel.return_value = None
        _, issues = runtime_diagnostics(self.bot)
        self.assertTrue(any('fuera de caché' in issue for issue in issues))

    def test_permissions(self):
        self.permissions.view_channel = False
        self.permissions.send_messages = False
        _, issues = runtime_diagnostics(self.bot)
        self.assertIn('falta permiso Ver canal', issues)
        self.assertIn('falta permiso Enviar mensajes', issues)

    def test_thread_uses_thread_permission(self):
        self.channel.parent_id = 456
        self.permissions.send_messages = False
        _, issues = runtime_diagnostics(self.bot)
        self.assertNotIn('falta permiso Enviar mensajes', issues)
        self.permissions.send_messages_in_threads = False
        _, issues = runtime_diagnostics(self.bot)
        self.assertIn('falta permiso Enviar mensajes', issues)

    def test_disabled_intents_and_missing_cogs(self):
        self.bot.intents.presences = False
        self.bot.get_cog = lambda name: None
        with patch.dict(os.environ, {'AI_ENABLED': 'true'}):
            _, issues = runtime_diagnostics(self.bot)
        self.assertIn('intent presences deshabilitado en el cliente', issues)
        self.assertIn('Events no cargado', issues)
        self.assertIn('AI_ENABLED=true pero Asistente no cargado', issues)


class NotificationDeliveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # PartySessionManager initializes persistence; never touch real stats.
        for target, value in (('core.party_session.stats', {}),
                              ('core.party_session.save_stats', Mock())):
            isolated = patch(target, value)
            isolated.start()
            self.addCleanup(isolated.stop)
        channel = patch('core.helpers.get_channel_id', return_value=123)
        channel.start()
        self.addCleanup(channel.stop)
        self.bot, self.channel, _ = runtime_bot()

    async def test_cached_channel_delivery(self):
        result = await send_notification('test', self.bot, return_message=True)
        self.assertIs(result, self.channel.send.return_value)
        self.bot.fetch_channel.assert_not_awaited()

    async def test_cache_miss_uses_exact_configured_id(self):
        self.bot.get_channel.return_value = None
        result = await send_notification('test', self.bot, return_message=True)
        self.assertIs(result, self.channel.send.return_value)
        self.bot.fetch_channel.assert_awaited_once_with(123)
        self.channel.send.assert_awaited_once_with('test')

    async def test_no_channel_never_fetches_or_sends(self):
        with patch('core.helpers.get_channel_id', return_value=None):
            result = await send_notification('test', self.bot, return_message=True)
        self.assertIsNone(result)
        self.bot.fetch_channel.assert_not_awaited()
        self.channel.send.assert_not_awaited()

    async def test_invalid_channel_fails_closed(self):
        with patch('core.helpers.get_channel_id', side_effect=ValueError):
            result = await send_notification('test', self.bot, return_message=True)
        self.assertIsNone(result)
        self.channel.send.assert_not_awaited()

    async def test_forbidden_logs_permissions_not_generic_http(self):
        response = SimpleNamespace(status=403, reason='Forbidden')
        self.channel.send.side_effect = discord.Forbidden(response, 'Missing Permissions')
        with self.assertLogs('dsbot', level='ERROR') as logs:
            result = await send_notification('test', self.bot, return_message=True)
        self.assertIsNone(result)
        self.assertIn('Sin permisos', '\n'.join(logs.output))
        self.channel.send.assert_awaited_once()

    async def test_missing_channel_is_actionable(self):
        self.bot.get_channel.return_value = None
        response = SimpleNamespace(status=404, reason='Not Found')
        self.bot.fetch_channel.side_effect = discord.NotFound(response, 'Unknown Channel')
        with self.assertLogs('dsbot', level='ERROR') as logs:
            result = await send_notification('test', self.bot, return_message=True)
        self.assertIsNone(result)
        self.assertIn('No existe el canal', '\n'.join(logs.output))
        self.channel.send.assert_not_awaited()

    async def test_failed_probe_never_confirms_delivery(self):
        ctx = SimpleNamespace(channel=SimpleNamespace(id=456), send=AsyncMock())
        cog = ConfigCog(self.bot)
        with patch('cogs.config.get_channel_id', return_value=123), \
             patch('cogs.config.send_notification', new=AsyncMock(return_value=None)):
            await ConfigCog.test_notification.callback(cog, ctx)
        reply = ctx.send.await_args.args[0]
        self.assertIn('No se pudo enviar', reply)
        self.assertNotIn('✅', reply)

    async def test_successful_probe_confirms_only_after_message(self):
        ctx = SimpleNamespace(channel=SimpleNamespace(id=456), send=AsyncMock())
        cog = ConfigCog(self.bot)
        with patch('cogs.config.get_channel_id', return_value=123), \
             patch('cogs.config.send_notification', new=AsyncMock(return_value=object())) as send:
            await ConfigCog.test_notification.callback(cog, ctx)
        self.assertTrue(send.await_args.kwargs['return_message'])
        self.assertIn('✅', ctx.send.await_args.args[0])

    async def test_deploy_failure_does_not_mark_delivered(self):
        cog = EventsCog(self.bot)
        with patch.dict(os.environ, {'NOTIFY_DEPLOY': 'true'}), \
             patch('cogs.events.send_notification', new=AsyncMock(side_effect=[None, object()])) as send:
            await cog._send_deploy_notification_once()
            self.assertFalse(cog.deploy_notification_sent)
            await cog._send_deploy_notification_once()
            self.assertTrue(cog.deploy_notification_sent)
            await cog._send_deploy_notification_once()
        self.assertEqual(send.await_count, 2)
        self.assertTrue(send.await_args.kwargs['return_message'])

    async def test_other_bot_spam_does_not_track_or_write_stats(self):
        cog = EventsCog(self.bot)
        other = SimpleNamespace(bot=True)
        message = SimpleNamespace(author=other)
        with patch.dict('cogs.events.config', {'ignore_bots': True}), \
             patch('cogs.events.save_message_event') as save:
            for _ in range(200):
                await cog.on_message(message)
        save.assert_not_called()
        self.assertEqual(cog.event_counts, {'presence': 0, 'voice': 0, 'message': 0})
        self.assertEqual(cog.last_event_at, {})

    async def test_periodic_health_does_not_claim_bot_works(self):
        manager = SimpleNamespace(active_sessions={})
        health = SessionHealthCheck(self.bot, manager, manager, manager, {})
        with patch.object(health, '_check_game_sessions', new=AsyncMock(return_value=0)), \
             patch.object(health, '_check_party_sessions', new=AsyncMock(return_value=0)), \
             patch.object(health, '_cleanup_orphaned_sessions_in_stats', new=AsyncMock(return_value=0)), \
             patch('core.runtime_health.get_channel_id', return_value=None), \
             self.assertLogs('dsbot', level='INFO') as logs:
            await health.periodic_check()
        text = '\n'.join(logs.output)
        self.assertIn('notificaciones sin canal', text)
        self.assertNotIn('Todo OK', text)
