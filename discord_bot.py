"""
Discord bot for trusted moderators (optional; runs inside the backend when DISCORD_TOKEN is set).

Slash commands, all under /lv and only usable by the Discord user ids in DISCORD_ADMIN_IDS:
    /lv ban user [duration] [purge] [reason]    /lv unban user        /lv purge user (asks for confirmation)
    /lv find query     /lv latest     /lv banned     /lv maintenance on|off|status     /lv status     /lv log

The user field autocompletes from the database. Replies are only visible to the person who used the command; with
DISCORD_LOG_CHANNEL_ID set, every action is also posted to that channel. Actions go through admin.py like the CLI
and the admin panel, and the stream is resynced at once.

Setup: README.md, "Discord bot".
"""
import datetime

import discord
from discord import app_commands

import admin
import config
import eventlog
from admin_api import latest_votes, status_summary

BLUE, RED, GREEN, YELLOW = 0x256ABF, 0xD64545, 0x1BAF7A, 0xEDA100
DURATIONS = ['30m', '1h', '6h', '1d', '7d', '30d', 'perm']


def _who(interaction: discord.Interaction) -> str:
    return f'discord:{interaction.user.name}'


def _user_embed(u: dict, title: str | None = None, color: int = BLUE) -> discord.Embed:
    embed = discord.Embed(title=title or u['username'], url=u['channel_url'], color=color)
    if title:
        embed.description = f'**{discord.utils.escape_markdown(u["username"])}**'
    embed.add_field(name='Level', value=str(u['level']))
    embed.add_field(name='Votes', value=f'{u["votes"]:,}')
    if u['banned']:
        until = 'permanently' if u['permanent'] else f'until {u["banned_until"][:16].replace("T", " ")}'
        embed.add_field(name='Banned', value=until)
    embed.set_footer(text=u['user_id'])
    if (u.get('image_url') or '').startswith('https://'):
        embed.set_thumbnail(url=u['image_url'])
    return embed


class ConfirmPurge(discord.ui.View):
    def __init__(self, bot: 'AdminBot', user_id: str, requester: int):
        super().__init__(timeout=60)
        self.bot, self.user_id, self.requester = bot, user_id, requester

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.requester

    @discord.ui.button(label='Remove all their votes', style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, _button):
        self.stop()
        await self.bot.act(interaction, lambda: admin.purge(self.user_id, _who(interaction)), RED, edit=True)

    @discord.ui.button(label='Cancel', style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, _button):
        self.stop()
        await interaction.response.edit_message(content='Cancelled.', embed=None, view=None)


class AdminBot(discord.Client):
    def __init__(self, server=None):
        super().__init__(intents=discord.Intents.none())  # slash commands need no (privileged) intents
        self.server = server
        self.tree = app_commands.CommandTree(self)
        self.tree.interaction_check = self._trusted
        self.tree.add_command(self._commands())

    async def _trusted(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id in config.DISCORD_ADMIN_IDS:
            return True
        if interaction.type == discord.InteractionType.application_command:
            await interaction.response.send_message('You are not allowed to use LiveVote admin commands.',
                                                    ephemeral=True)
        return False

    async def setup_hook(self):
        if config.DISCORD_GUILD_ID:  # commands appear at once on this server (global sync can take an hour)
            guild = discord.Object(id=config.DISCORD_GUILD_ID)
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
        else:
            await self.tree.sync()

    async def on_ready(self):
        eventlog.info('discord', f'Discord bot online as {self.user} ({len(config.DISCORD_ADMIN_IDS)} trusted users)')

    def resync(self):
        if self.server:
            self.server.broadcast_status()

    async def log_to_channel(self, text: str, embed: discord.Embed | None = None):
        if not config.DISCORD_LOG_CHANNEL_ID:
            return
        channel = self.get_channel(config.DISCORD_LOG_CHANNEL_ID)
        try:
            channel = channel or await self.fetch_channel(config.DISCORD_LOG_CHANNEL_ID)
            await channel.send(text, embed=embed)
        except discord.DiscordException as e:
            eventlog.warn('discord', f'Could not post to the Discord log channel: {e}')

    async def act(self, interaction: discord.Interaction, action, color: int, edit: bool = False):
        """Runs an admin action, replies (privately), resyncs the stream and posts to the log channel."""
        reply = interaction.response.edit_message if edit else interaction.response.send_message
        try:
            result = action()
        except admin.AdminError as e:
            await reply(content=f'⚠️ {e}', embed=None, view=None) if edit else await reply(f'⚠️ {e}', ephemeral=True)
            return
        self.resync()
        embed = _user_embed(result, '✅ ' + result['message'], color) if 'username' in result else None
        text = None if embed else '✅ ' + result['message']
        if edit:
            await reply(content=text, embed=embed, view=None)
        else:
            await reply(text, embed=embed, ephemeral=True)
        await self.log_to_channel(f'🛡️ {interaction.user.mention}: {result["message"]}')

    def _commands(self) -> app_commands.Group:
        bot = self
        group = app_commands.Group(name='lv', description='LiveVote admin')

        async def user_autocomplete(interaction: discord.Interaction, current: str):
            if interaction.user.id not in config.DISCORD_ADMIN_IDS or len(current) < 2:
                return []
            choices = []
            for u in admin.find_users(current, limit=25):
                label = f'{u["username"]} · Lv {u["level"]} · {u["votes"]} votes' + (' · BANNED' if u['banned'] else '')
                choices.append(app_commands.Choice(name=label[:100], value=u['user_id']))
            return choices

        async def duration_autocomplete(_interaction, current: str):
            return [app_commands.Choice(name=d, value=d) for d in DURATIONS if d.startswith(current.lower())]

        @group.command(name='ban', description='Ban a user: their votes stop counting')
        @app_commands.describe(user='name or channel id', duration='30m, 2h, 7d, perm (default: permanent)',
                               purge='also remove the votes they cast so far', reason='kept in the admin log')
        @app_commands.autocomplete(user=user_autocomplete, duration=duration_autocomplete)
        async def ban(interaction: discord.Interaction, user: str, duration: str | None = None,
                      purge: bool = False, reason: str | None = None):
            await bot.act(interaction, lambda: admin.ban(user, duration, purge, reason or '', _who(interaction)), RED)

        @group.command(name='unban', description='Lift a ban')
        @app_commands.autocomplete(user=user_autocomplete)
        async def unban(interaction: discord.Interaction, user: str):
            await bot.act(interaction, lambda: admin.unban(user, _who(interaction)), GREEN)

        @group.command(name='purge', description='Remove the effect of all votes a user cast so far (asks first)')
        @app_commands.autocomplete(user=user_autocomplete)
        async def purge(interaction: discord.Interaction, user: str):
            try:
                target = admin.user_info(admin.resolve_user(user))
            except admin.AdminError as e:
                await interaction.response.send_message(f'⚠️ {e}', ephemeral=True)
                return
            await interaction.response.send_message(
                f'Remove all **{target["votes"]:,}** votes of this user? Their points are taken off every country.',
                embed=_user_embed(target), view=ConfirmPurge(bot, target['user_id'], interaction.user.id),
                ephemeral=True)

        @group.command(name='find', description='Search users by name or channel id')
        async def find(interaction: discord.Interaction, query: str):
            users = admin.find_users(query, limit=10)
            if not users:
                await interaction.response.send_message('No users found.', ephemeral=True)
                return
            lines = [f'**{discord.utils.escape_markdown(u["username"])}** · Lv {u["level"]} · {u["votes"]:,} votes'
                     f'{" · 🚫 banned" if u["banned"] else ""}\n`{u["user_id"]}`' for u in users]
            await interaction.response.send_message(
                embed=discord.Embed(title=f'Users matching "{query}"', description='\n'.join(lines), color=BLUE),
                ephemeral=True)

        @group.command(name='latest', description='The newest votes (also uncounted ones of banned users)')
        async def latest(interaction: discord.Interaction):
            lines = [f'`{v["time"][11:]}` {v["country"]} **{discord.utils.escape_markdown(v["user"]["username"])}**'
                     f'{"" if v["counted"] else " · not counted"}' for v in latest_votes(20)]
            await interaction.response.send_message(
                embed=discord.Embed(title='Latest votes', description='\n'.join(lines) or 'No votes yet.', color=BLUE),
                ephemeral=True)

        @group.command(name='banned', description='Currently banned users')
        async def banned(interaction: discord.Interaction):
            users = admin.banned_users()
            lines = [f'**{discord.utils.escape_markdown(u["username"])}** · '
                     f'{"permanent" if u["permanent"] else "until " + u["banned_until"][:16].replace("T", " ")}'
                     f'\n`{u["user_id"]}`' for u in users[:25]]
            await interaction.response.send_message(
                embed=discord.Embed(title=f'Banned users ({len(users)})', description='\n'.join(lines) or 'Nobody.',
                                    color=RED), ephemeral=True)

        @group.command(name='maintenance', description='Stream maintenance: fallback picture, or a countdown with an end time')
        @app_commands.describe(duration='scheduled: 30m, 2h, 1d (shows a countdown, pauses votes, ends by itself)',
                               until='until a fixed time: 17:00 UTC, Saturday 17:00 UTC, 2026-12-05 17:00 UTC',
                               message='shown on the countdown page', keep_votes='keep counting votes meanwhile',
                               reason='kept in the admin log')
        @app_commands.choices(state=[app_commands.Choice(name=s, value=s) for s in ('on', 'off', 'status')])
        async def maintenance(interaction: discord.Interaction, state: app_commands.Choice[str],
                              duration: str | None = None, until: str | None = None, message: str | None = None,
                              keep_votes: bool = False, reason: str | None = None):
            if state.value == 'status':
                m = admin.maintenance_status()
                if not m['maintenance']:
                    text = '▶️ Maintenance is **off**: the stream shows the page.'
                else:
                    text = f'🛠️ Maintenance is **on** (since {m["since"]}, by {m["by"]})'
                    if m.get('until'):
                        end = int(datetime.datetime.fromisoformat(m['until']).timestamp())
                        text += f', ends <t:{end}:t> (<t:{end}:R>)'
                    text += ', votes paused.' if m.get('votes_paused') else ', votes counting.'
                await interaction.response.send_message(text, ephemeral=True)
                return
            await bot.act(interaction, lambda: admin.maintenance_command(
                state.value, _who(interaction), reason or '', until, duration, message or '',
                False if keep_votes else None), YELLOW)

        @group.command(name='status', description='Stream state, votes and viewers')
        async def status(interaction: discord.Interaction):
            s = status_summary(bot.server)
            embed = discord.Embed(title='LiveVote status', color=YELLOW if s['maintenance'] else GREEN)
            embed.add_field(name='Stream', value='🛠️ maintenance' if s['maintenance'] else '▶️ live page')
            embed.add_field(name='Counted votes', value=f'{s["votes"]:,}')
            embed.add_field(name='Banned', value=str(s['banned']))
            if s.get('viewers_public') is not None:
                embed.add_field(name='Website viewers', value=str(s['viewers_public']))
            await interaction.response.send_message(embed=embed, ephemeral=True)

        @group.command(name='log', description='The latest admin actions')
        async def log(interaction: discord.Interaction):
            lines = []
            for e in admin.recent_actions(15):
                target = e.get('username') or e.get('reason') or ''
                lines.append(f'`{e["time"][5:16].replace("T", " ")}` {e["actor"]} · **{e["action"]}** '
                             f'{discord.utils.escape_markdown(str(target))}')
            await interaction.response.send_message(
                embed=discord.Embed(title='Admin log', description='\n'.join(lines) or 'No actions yet.', color=BLUE),
                ephemeral=True)

        return group


async def run_bot(server=None) -> None:
    """Runs until cancelled. A wrong token or a Discord outage is reported, never fatal for the backend."""
    if not config.DISCORD_ADMIN_IDS:
        eventlog.warn('discord', 'DISCORD_ADMIN_IDS is empty, nobody could use the Discord bot. Not starting it.')
        return
    bot = AdminBot(server)
    try:
        await bot.start(config.DISCORD_TOKEN)
    except discord.LoginFailure:
        eventlog.error('discord', 'Discord bot login failed, check DISCORD_TOKEN')
    except Exception as e:
        eventlog.error('discord', f'Discord bot stopped: {type(e).__name__}: {e}', exc=e)
    finally:
        if not bot.is_closed():
            await bot.close()
