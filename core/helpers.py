"""
Módulo de funciones auxiliares
Funciones helper para el bot
"""

import re
import discord
import asyncio
import logging
from core.persistence import get_channel_id

logger = logging.getLogger('dsbot')


def is_link_spam(message_content):
    """Detecta si un mensaje es principalmente links/URLs
    
    Args:
        message_content: Contenido del mensaje
        
    Returns:
        True si el mensaje es spam de links, False si es contenido válido
    """
    if not message_content or len(message_content) == 0:
        return True
    
    # Regex para detectar URLs
    url_pattern = r'http[s]?://(?:[a-zA-Z]|[0-9]|[$-_@.&+]|[!*\\(\\),]|(?:%[0-9a-fA-F][0-9a-fA-F]))+'
    urls = re.findall(url_pattern, message_content, re.IGNORECASE)
    
    # Si no hay URLs, no es spam
    if not urls:
        return False
    
    # Calcular longitud total de URLs
    url_length = sum(len(url) for url in urls)
    
    # Si las URLs ocupan más del 70% del mensaje, considerarlo spam
    if url_length / len(message_content) > 0.7:
        return True
    
    # Si el mensaje tiene solo 1-2 palabras además del link, considerarlo spam
    content_without_urls = message_content
    for url in urls:
        content_without_urls = content_without_urls.replace(url, '')
    
    # Contar palabras reales (sin URLs)
    words = [w for w in content_without_urls.split() if len(w) > 0]
    if len(words) <= 2:
        return True
    
    return False


def get_activity_verb(activity_type):
    """Traduce el tipo de actividad al español"""
    verbs = {
        'playing': 'jugando',
        'streaming': 'transmitiendo',
        'watching': 'viendo',
        'listening': 'escuchando'
    }
    return verbs.get(activity_type, activity_type)


def get_primary_game_activity(activities):
    """
    Obtiene la actividad de juego principal, ignorando Spotify y actividades secundarias.
    
    Prioridad:
    1. playing (juegos) - MÁS IMPORTANTE
    2. streaming (Twitch/YouTube)
    3. watching (viendo contenido)
    
    Ignora:
    - listening (Spotify, música) - NO es un juego
    - custom (estados personalizados)
    
    Args:
        activities: Lista de discord.Activity del usuario
        
    Returns:
        discord.Activity principal o None si no hay juegos
    
    Ejemplo:
        activities = [
            <Spotify: "Kanye West">,          # listening - ignorado
            <Game: "League of Legends">,      # playing - SELECCIONADO ✅
            <CustomActivity: "Estudiando">    # custom - ignorado
        ]
        → Retorna: <Game: "League of Legends">
    """
    if not activities:
        return None
    
    # Orden de prioridad (de mayor a menor)
    priority_order = [
        discord.ActivityType.playing,     # Juegos (prioridad 1)
        discord.ActivityType.streaming,   # Streaming (prioridad 2)
        discord.ActivityType.watching,    # Viendo (prioridad 3)
    ]
    
    # Buscar en orden de prioridad
    for activity_type in priority_order:
        for activity in activities:
            if activity.type == activity_type:
                # Encontramos la actividad de mayor prioridad
                return activity
    
    # No hay actividades de juego
    return None


async def send_notification(message, bot, return_message=False):
    """Envía un mensaje al canal configurado con manejo de errores robusto
    
    Args:
        message: Contenido del mensaje a enviar
        bot: Instancia del bot
        return_message: Si True, retorna el objeto Message enviado (para poder borrarlo después)
        
    Returns:
        discord.Message si return_message=True y envío exitoso, None en otro caso
    """
    try:
        channel_id = get_channel_id()
    except (ValueError, TypeError):
        logger.error('DISCORD_CHANNEL_ID inválido: debe ser el ID numérico del canal')
        return None
    if not channel_id:
        logger.warning('⚠️  No hay canal configurado. Configura DISCORD_CHANNEL_ID o usa !setchannel')
        return None
    
    try:
        channel = bot.get_channel(channel_id)
        if channel is None:
            # A cache miss alone does not establish that Discord denied access.
            channel = await asyncio.wait_for(bot.fetch_channel(channel_id), timeout=10)
        if channel and hasattr(channel, 'send'):
            sent_message = await channel.send(message)
            logger.info(f'✅ Notificación enviada: {message[:50]}...')
            if return_message:
                return sent_message
        else:
            logger.error(f'⚠️  No se encontró el canal con ID {channel_id}')
            return None
    except discord.errors.Forbidden:
        logger.error(f'⚠️  Sin permisos para ver/enviar mensajes al canal {channel_id}')
        return None
    except discord.errors.NotFound:
        logger.error(f'No existe el canal de notificaciones {channel_id}; revisar DISCORD_CHANNEL_ID')
        return None
    except discord.errors.HTTPException as e:
        if e.status == 429:  # Rate limited
            retry_after = e.retry_after if hasattr(e, 'retry_after') else 1.0
            logger.warning(f'⚠️  Rate limited. Esperando {retry_after}s...')
            await asyncio.sleep(retry_after)
            try:
                sent_message = await channel.send(message)
                if return_message:
                    return sent_message
            except Exception as retry_error:
                logger.error(f'❌ Error al reintentar: {retry_error}')
                return None
        else:
            logger.error(f'❌ Error HTTP: {e}')
            return None
    except Exception as e:
        logger.error(f'❌ Error al enviar notificación: {e}')
        return None

