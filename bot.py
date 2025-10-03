import json
import asyncio
from pyrogram import Client, filters
from pyrogram.types import Message
from pyrogram.errors import PeerIdInvalid, ChannelPrivate
import hashlib
import time
from datetime import datetime, timedelta
import pytz
import sys
import threading

print("🎥 Starting Complete Video Bot with Auto-Cleanup...")

# Sri Lanka timezone
SRI_LANKA_TZ = pytz.timezone('Asia/Colombo')

# Global storage
video_database = {}
user_access_log = {}
sent_videos_tracker = {}

class CompleteVideoBot:
    def __init__(self, config):
        self.config = config
        self.client = Client(
            "complete_bot",
            api_id=config['api_id'],
            api_hash=config['api_hash'],
            bot_token=config['bot_token'],
            in_memory=True
        )
        self.cleanup_running = False
        self.setup_handlers()

    def setup_handlers(self):
        # Handler for new videos in private channel
        @self.client.on_message(
            filters.chat(self.config['private_channel_id']) &
            (filters.video | filters.document)
        )
        async def handle_video_upload(client, message: Message):
            await self.process_video(message)

        # Handler for /attend command
        @self.client.on_message(filters.command("attend") & filters.private)
        async def handle_attend_command(client, message: Message):
            await self.process_attend_command(message)

        # Handler for /start command
        @self.client.on_message(filters.command("start"))
        async def handle_start(client, message: Message):
            await self.send_welcome(message)

        # Handler for /stats command (admin only)
        @self.client.on_message(filters.command("stats"))
        async def handle_stats(client, message: Message):
            await self.show_stats(message)

        # Handler for /broadcast command (admin only)
        @self.client.on_message(filters.command("broadcast"))
        async def handle_broadcast(client, message: Message):
            await self.broadcast_message(message)

        # Handler for /cleanup command (admin only)
        @self.client.on_message(filters.command("cleanup"))
        async def handle_cleanup(client, message: Message):
            await self.manual_cleanup(message)

        # Handler for /codes command (admin only)
        @self.client.on_message(filters.command("codes"))
        async def handle_codes(client, message: Message):
            await self.show_active_codes(message)

    def is_admin(self, user_id: int) -> bool:
        """Check if user is admin"""
        return user_id == self.config['admin_id']

    def get_sri_lanka_time(self, dt=None):
        """Convert to Sri Lanka time (IST)"""
        if dt is None:
            dt = datetime.now(pytz.utc)
        elif dt.tzinfo is None:
            dt = pytz.utc.localize(dt)
        return dt.astimezone(SRI_LANKA_TZ)

    def format_sri_lanka_time(self, dt=None):
        """Format datetime in Sri Lanka time"""
        sl_time = self.get_sri_lanka_time(dt)
        return sl_time.strftime('%Y-%m-%d %H:%M:%S IST')

    def get_current_sri_lanka_time(self):
        """Get current Sri Lanka time as formatted string"""
        return self.format_sri_lanka_time()

    async def process_video(self, message: Message):
        """Process new video uploads"""
        try:
            print(f"🎥 New video detected at {self.get_current_sri_lanka_time()}")

            # Generate temporary code (10 characters)
            temp_code = hashlib.md5(f"{message.id}_{time.time()}_{message.chat.id}".encode()).hexdigest()[:10]

            # Get file information
            if message.video:
                file_id = message.video.file_id
                file_size = message.video.file_size
                mime_type = "video/mp4"
                duration = message.video.duration
            else:
                file_id = message.document.file_id
                file_size = message.document.file_size
                mime_type = message.document.mime_type
                duration = 0

            # Store video information with creation and expiry times
            created_at = datetime.now(pytz.utc)
            expires_at = created_at + timedelta(days=7)

            video_database[temp_code] = {
                'file_id': file_id,
                'channel_message_id': message.id,
                'channel_id': message.chat.id,
                'caption': message.caption,
                'file_size': file_size,
                'mime_type': mime_type,
                'duration': duration,
                'created_at': created_at,
                'expires_at': expires_at,
                'access_count': 0
            }

            # Prepare caption for notification
            caption = message.caption or "No description"
            if len(caption) > 150:
                caption = caption[:150] + "..."

            # Get bot info for the link
            bot_me = await self.client.get_me()

            # Format expiry time in Sri Lanka time
            expires_at_sl = self.format_sri_lanka_time(expires_at)

            # Create notification message
            notification_text = (
                "📹 **NEW VIDEO UPLOADED**\n\n"
                f"📝 **Description:** {caption}\n\n"
                f"🔐 **Access Code:** `{temp_code}`\n\n"
                f"📊 **File Info:** {self.format_size(file_size)}"
                f"{f' | ⏱️ {self.format_duration(duration)}' if duration else ''}\n"
                f"🕒 **Valid Until:** {expires_at_sl}\n\n"
                "**How to Access:**\n"
                f"1. Message @{bot_me.username}\n"
                f"2. Send: `/attend {temp_code}`\n\n"
                "🔒 *Protected content - No forwarding/saving*"
            )

            # Send notification
            sent_message = await self.client.send_message(
                chat_id=self.config['target_chat_id'],
                text=notification_text,
                protect_content=True
            )

            print(f"✅ Video stored with code: {temp_code}")
            print(f"📅 Will expire on: {expires_at_sl}")

            # Notify admin
            await self.client.send_message(
                chat_id=self.config['admin_id'],
                text=f"✅ New video processed\nCode: `{temp_code}`\nExpires: {expires_at_sl}\n\n{caption}"
            )

        except Exception as e:
            print(f"❌ Error processing video: {e}")
            try:
                await self.client.send_message(
                    chat_id=self.config['admin_id'],
                    text=f"❌ Error processing video: {str(e)}"
                )
            except:
                pass

    async def process_attend_command(self, message: Message):
        """Handle /attend command from users"""
        try:
            user_id = message.from_user.id
            command_parts = message.text.split()

            if len(command_parts) < 2:
                await message.reply_text(
                    "🔐 **Video Access System**\n\n"
                    "**Usage:** `/attend [CODE]`\n\n"
                    "**Example:** `/attend a1b2c3d4e5`\n\n"
                    "Get the access code from the notification message."
                )
                return

            temp_code = command_parts[1].strip().lower()

            # Clean expired videos first
            await self.clean_expired_videos()

            # Check if code exists
            if temp_code not in video_database:
                await message.reply_text(
                    "❌ **INVALID CODE**\n\n"
                    "This code doesn't exist or has expired.\n"
                    "Please check the code and try again."
                )
                return

            video_info = video_database[temp_code]

            # Check if user already accessed this video
            user_key = f"{user_id}_{temp_code}"
            if user_key in user_access_log:
                await message.reply_text(
                    "⚠️ **ALREADY ACCESSED**\n\n"
                    "You have already accessed this video.\n"
                    "Check your chat history for the video message."
                )
                return

            print(f"🎬 User {user_id} accessing video with code: {temp_code}")

            # Send the video with protection
            try:
                if 'video' in video_info['mime_type']:
                    sent_video = await self.client.send_video(
                        chat_id=user_id,
                        video=video_info['file_id'],
                        caption=video_info['caption'],
                        protect_content=True,
                        has_spoiler=False
                    )
                else:
                    sent_video = await self.client.send_document(
                        chat_id=user_id,
                        document=video_info['file_id'],
                        caption=video_info['caption'],
                        protect_content=True
                    )

                # Store sent video info for auto-deletion
                delete_time = datetime.now(pytz.utc) + timedelta(hours=12)
                sent_videos_tracker[sent_video.id] = {
                    'user_id': user_id,
                    'sent_time': datetime.now(pytz.utc),
                    'delete_time': delete_time,
                    'video_code': temp_code
                }

                # Format times for user message
                delete_time_sl = self.format_sri_lanka_time(delete_time)
                video_expiry_sl = self.format_sri_lanka_time(video_info['expires_at'])

                # Update access count and log user access
                video_info['access_count'] += 1
                user_access_log[user_key] = datetime.now(pytz.utc)

                # Send confirmation message
                await message.reply_text(
                    "✅ **VIDEO SENT SUCCESSFULLY**\n\n"
                    "📹 The video has been delivered to this chat.\n\n"
                    "🔒 **Security Features:**\n"
                    "• No forwarding allowed\n"
                    "• No saving to device\n"
                    "• One-time access only\n"
                    "• Auto-deletion in 12 hours\n\n"
                    f"🕒 **Video access expires:** {video_expiry_sl}\n"
                    f"🗑️ **Auto-deletion at:** {delete_time_sl}\n"
                    f"📊 **Total accesses:** {video_info['access_count']}\n\n"
                    "Thank you for using our secure delivery system! 🛡️"
                )

                print(f"✅ Video sent to user {user_id}, scheduled for deletion at {delete_time_sl}")

                # Notify admin about access
                try:
                    user_info = f"@{message.from_user.username}" if message.from_user.username else f"User {user_id}"
                    await self.client.send_message(
                        chat_id=self.config['admin_id'],
                        text=f"🎬 Video accessed\nCode: `{temp_code}`\nBy: {user_info}\nTotal accesses: {video_info['access_count']}"
                    )
                except:
                    pass

            except Exception as e:
                print(f"❌ Error sending video: {e}")
                await message.reply_text(
                    "❌ **DELIVERY FAILED**\n\n"
                    "Failed to send the video. This could be due to:\n"
                    "• File size limitations\n"
                    "• Network issues\n"
                    "• Temporary restrictions\n\n"
                    "Please try again in a few minutes."
                )

        except Exception as e:
            print(f"❌ Error in /attend command: {e}")
            await message.reply_text(
                "❌ **SYSTEM ERROR**\n\n"
                "An error occurred while processing your request.\n"
                "Please try again later."
            )

    async def clean_expired_videos(self):
        """Clean up expired videos from database"""
        current_time = datetime.now(pytz.utc)
        expired_codes = []

        for code, video_info in video_database.items():
            if current_time > video_info['expires_at']:
                expired_codes.append(code)

        for code in expired_codes:
            del video_database[code]
            print(f"🗑️ Removed expired video code: {code} at {self.get_current_sri_lanka_time()}")

        # Clean old user access logs (older than 30 days)
        old_logs = []
        for user_key, access_time in user_access_log.items():
            if current_time > access_time + timedelta(days=30):
                old_logs.append(user_key)

        for user_key in old_logs:
            del user_access_log[user_key]

        return len(expired_codes)

    async def auto_cleanup_worker(self):
        """Background worker to clean up expired videos and delete old messages"""
        while self.cleanup_running:
            try:
                current_time = datetime.now(pytz.utc)

                # Clean expired videos from database
                expired_count = await self.clean_expired_videos()

                # Delete old sent videos (12 hours old)
                videos_to_delete = []
                for message_id, video_info in sent_videos_tracker.items():
                    if current_time > video_info['delete_time']:
                        videos_to_delete.append(message_id)

                deleted_count = 0
                for message_id in videos_to_delete:
                    try:
                        video_info = sent_videos_tracker[message_id]
                        await self.client.delete_messages(
                            chat_id=video_info['user_id'],
                            message_ids=message_id
                        )
                        print(f"🗑️ Auto-deleted video message {message_id} for user {video_info['user_id']}")
                        del sent_videos_tracker[message_id]
                        deleted_count += 1
                    except Exception as e:
                        print(f"❌ Failed to delete message {message_id}: {e}")
                        if message_id in sent_videos_tracker:
                            del sent_videos_tracker[message_id]

                if expired_count > 0 or deleted_count > 0:
                    print(f"🧹 Cleanup: {expired_count} expired videos, {deleted_count} deleted messages")

                await asyncio.sleep(3600)  # Wait 1 hour

            except Exception as e:
                print(f"❌ Cleanup worker error: {e}")
                await asyncio.sleep(300)

    async def send_welcome(self, message: Message):
        """Send welcome message"""
        welcome_text = (
            "🎬 **Secure Video Delivery Bot**\n\n"
            "This bot provides secure, protected access to video content.\n\n"
            "🔐 **How to use:**\n"
            "1. Get an access code from notifications\n"
            "2. Send: `/attend YOUR_CODE`\n"
            "3. Receive the protected video\n\n"
            "🛡️ **Security Features:**\n"
            "• No forwarding allowed\n"
            "• No saving to device\n"
            "• One-time access per user\n"
            "• Auto-expiring codes (7 days)\n"
            "• Auto-deletion of videos (12 hours)\n\n"
            "**Commands:**\n"
            "• `/attend [code]` - Access a video\n"
            "• `/start` - Show this help\n\n"
            "All times shown in Sri Lanka Time (IST)\n\n"
            "Need help? Contact the administrator."
        )
        await message.reply_text(welcome_text)

    async def show_stats(self, message: Message):
        """Show bot statistics (admin only)"""
        try:
            if not self.is_admin(message.from_user.id):
                await message.reply_text("❌ Admin access required.")
                return

            await self.clean_expired_videos()

            total_videos = len(video_database)
            total_accesses = sum(video['access_count'] for video in video_database.values())
            tracked_messages = len(sent_videos_tracker)
            unique_users = len(set([key.split('_')[0] for key in user_access_log.keys()]))

            stats_text = (
                "📊 **Bot Statistics**\n\n"
                f"• **Active Videos:** {total_videos}\n"
                f"• **Total Accesses:** {total_accesses}\n"
                f"• **Unique Users:** {unique_users}\n"
                f"• **Tracked Messages:** {tracked_messages}\n"
                f"• **User Access Logs:** {len(user_access_log)}\n"
                f"• **Current Time:** {self.get_current_sri_lanka_time()}\n\n"
                "**Recent Videos:**\n"
            )

            recent_videos = sorted(
                video_database.items(),
                key=lambda x: x[1]['created_at'],
                reverse=True
            )[:5]

            for code, video in recent_videos:
                expiry_time = self.format_sri_lanka_time(video['expires_at'])
                stats_text += f"• `{code}` - {video['access_count']} accesses - Expires: {expiry_time}\n"

            if not recent_videos:
                stats_text += "• No active videos\n"

            await message.reply_text(stats_text)

        except Exception as e:
            print(f"❌ Error showing stats: {e}")
            await message.reply_text("❌ Error generating statistics.")

    async def broadcast_message(self, message: Message):
        """Broadcast message to all users (admin only)"""
        try:
            if not self.is_admin(message.from_user.id):
                await message.reply_text("❌ Admin access required.")
                return

            command_parts = message.text.split(' ', 1)
            if len(command_parts) < 2:
                await message.reply_text(
                    "📢 **Broadcast Message**\n\n"
                    "**Usage:** `/broadcast your message here`\n\n"
                    "This will send your message to all users who have accessed videos."
                )
                return

            broadcast_text = command_parts[1]
            unique_users = set([int(key.split('_')[0]) for key in user_access_log.keys()])

            if not unique_users:
                await message.reply_text("❌ No users to broadcast to.")
                return

            await message.reply_text(f"📤 Starting broadcast to {len(unique_users)} users...")

            success_count = 0
            fail_count = 0

            for user_id in unique_users:
                try:
                    await self.client.send_message(
                        chat_id=user_id,
                        text=f"📢 **Announcement**\n\n{broadcast_text}"
                    )
                    success_count += 1
                    await asyncio.sleep(0.5)
                except Exception as e:
                    print(f"❌ Failed to send to {user_id}: {e}")
                    fail_count += 1

            await message.reply_text(
                f"✅ **Broadcast Complete**\n\n"
                f"• ✅ Successful: {success_count}\n"
                f"• ❌ Failed: {fail_count}\n"
                f"• 📊 Total: {len(unique_users)}"
            )

        except Exception as e:
            print(f"❌ Error in broadcast: {e}")
            await message.reply_text("❌ Error in broadcast.")

    async def manual_cleanup(self, message: Message):
        """Manual cleanup command (admin only)"""
        try:
            if not self.is_admin(message.from_user.id):
                await message.reply_text("❌ Admin access required.")
                return

            await message.reply_text("🧹 Starting manual cleanup...")

            expired_count = await self.clean_expired_videos()

            current_time = datetime.now(pytz.utc)
            videos_to_delete = []
            for message_id, video_info in sent_videos_tracker.items():
                if current_time > video_info['delete_time']:
                    videos_to_delete.append(message_id)

            deleted_count = 0
            for message_id in videos_to_delete:
                try:
                    video_info = sent_videos_tracker[message_id]
                    await self.client.delete_messages(
                        chat_id=video_info['user_id'],
                        message_ids=message_id
                    )
                    del sent_videos_tracker[message_id]
                    deleted_count += 1
                except Exception as e:
                    print(f"❌ Failed to delete message {message_id}: {e}")
                    if message_id in sent_videos_tracker:
                        del sent_videos_tracker[message_id]

            await message.reply_text(
                f"✅ **Manual Cleanup Complete**\n\n"
                f"• 🗑️ Expired videos removed: {expired_count}\n"
                f"• 🎬 Old messages deleted: {deleted_count}\n"
                f"• 📊 Remaining videos: {len(video_database)}\n"
                f"• ⏰ Current time: {self.get_current_sri_lanka_time()}"
            )

        except Exception as e:
            print(f"❌ Error in manual cleanup: {e}")
            await message.reply_text("❌ Error in manual cleanup.")

    async def show_active_codes(self, message: Message):
        """Show all active access codes (admin only)"""
        try:
            if not self.is_admin(message.from_user.id):
                await message.reply_text("❌ Admin access required.")
                return

            if not video_database:
                await message.reply_text("📭 No active video codes.")
                return

            codes_text = "🔐 **Active Access Codes**\n\n"
            
            for code, video_info in video_database.items():
                expiry_time = self.format_sri_lanka_time(video_info['expires_at'])
                caption = video_info['caption'][:50] + "..." if video_info['caption'] and len(video_info['caption']) > 50 else video_info['caption'] or "No caption"
                codes_text += f"• `{code}`\n  📝 {caption}\n  👥 {video_info['access_count']} accesses\n  ⏰ {expiry_time}\n\n"

            if len(codes_text) > 4000:
                parts = [codes_text[i:i+4000] for i in range(0, len(codes_text), 4000)]
                for part in parts:
                    await message.reply_text(part)
            else:
                await message.reply_text(codes_text)

        except Exception as e:
            print(f"❌ Error showing codes: {e}")
            await message.reply_text("❌ Error generating codes list.")

    def format_size(self, size_bytes):
        """Format file size to human readable"""
        if size_bytes is None:
            return "Unknown size"

        for unit in ['B', 'KB', 'MB', 'GB']:
            if size_bytes < 1024.0:
                return f"{size_bytes:.1f} {unit}"
            size_bytes /= 1024.0
        return f"{size_bytes:.1f} TB"

    def format_duration(self, seconds):
        """Format duration to MM:SS"""
        if seconds is None:
            return ""
        minutes = seconds // 60
        seconds = seconds % 60
        return f"{minutes:02d}:{seconds:02d}"

    async def start_bot(self):
        """Start the bot with cleanup worker"""
        try:
            await self.client.start()
            
            me = await self.client.get_me()
            print(f"🤖 Bot started: @{me.username}")
            print(f"📺 Monitoring channel: {self.config['private_channel_id']}")
            print(f"📨 Target chat: {self.config['target_chat_id']}")
            print(f"👑 Admin ID: {self.config['admin_id']}")
            print(f"🌏 Timezone: Sri Lanka (IST) - {self.get_current_sri_lanka_time()}")

            # Start cleanup worker
            self.cleanup_running = True
            asyncio.create_task(self.auto_cleanup_worker())
            print("🧹 Auto-cleanup worker started")

            # Clean expired videos on startup
            await self.clean_expired_videos()
            print("✅ Initial cleanup completed")

            # Notify admin
            try:
                await self.client.send_message(
                    chat_id=self.config['admin_id'],
                    text=f"🤖 Bot started successfully!\n\n"
                         f"• Bot: @{me.username}\n"
                         f"• Time: {self.get_current_sri_lanka_time()}\n"
                         f"• Active videos: {len(video_database)}\n\n"
                         f"Ready to receive videos and commands!"
                )
            except Exception as e:
                print(f"❌ Could not notify admin: {e}")

            print("\n🔍 Waiting for videos and /attend commands...")
            print("⏸️  Bot is running in Deepnote environment")

            # Keep the bot running
            while self.cleanup_running:
                await asyncio.sleep(10)

        except Exception as e:
            print(f"❌ Error starting bot: {e}")
            self.cleanup_running = False

    async def stop_bot(self):
        """Stop the bot gracefully"""
        self.cleanup_running = False
        try:
            await self.client.stop()
        except:
            pass

def setup_config():
    """Interactive setup for configuration"""
    print("🤖 Telegram Video Bot Setup")
    print("=" * 40)

    API_ID = input("Enter your API ID: ").strip()
    API_HASH = input("Enter your API Hash: ").strip()
    BOT_TOKEN = input("Enter your Bot Token: ").strip()
    PRIVATE_CHANNEL_ID = input("Enter Private Channel ID: ").strip()
    TARGET_CHAT_ID = input("Enter Target Chat ID: ").strip()
    ADMIN_USER_ID = input("Enter Admin User ID: ").strip()

    try:
        PRIVATE_CHANNEL_ID = int(PRIVATE_CHANNEL_ID)
        TARGET_CHAT_ID = int(TARGET_CHAT_ID)
        ADMIN_USER_ID = int(ADMIN_USER_ID)
    except ValueError:
        print("❌ Error: IDs must be numbers!")
        sys.exit(1)

    config = {
        'api_id': API_ID,
        'api_hash': API_HASH,
        'bot_token': BOT_TOKEN,
        'private_channel_id': PRIVATE_CHANNEL_ID,
        'target_chat_id': TARGET_CHAT_ID,
        'admin_id': ADMIN_USER_ID
    }

    with open('config.json', 'w') as f:
        json.dump(config, f, indent=4)

    print("\n✅ Configuration saved!")
    print(f"📺 Private Channel ID: {PRIVATE_CHANNEL_ID}")
    print(f"📨 Target Chat ID: {TARGET_CHAT_ID}")
    print(f"👑 Admin User ID: {ADMIN_USER_ID}")
    print("\n🚀 Starting bot...")
    
    return config

def load_config():
    """Load configuration from file"""
    try:
        with open('config.json', 'r') as f:
            return json.load(f)
    except FileNotFoundError:
        return None

def run_bot():
    """Run the bot in Deepnote-compatible way"""
    config = load_config()
    if not config:
        print("📝 Config file not found. Starting setup...")
        config = setup_config()
    
    if 'admin_id' not in config:
        print("❌ Admin ID not found in config.")
        sys.exit(1)

    # Create bot instance
    bot = CompleteVideoBot(config)
    
    # Run in a way that's compatible with Deepnote
    try:
        # Try to use nest_asyncio if available
        try:
            import nest_asyncio
            nest_asyncio.apply()
            print("🔧 Using nest_asyncio for event loop compatibility")
        except ImportError:
            print("🔧 nest_asyncio not available, using standard approach")
        
        # Start the bot
        asyncio.run(bot.start_bot())
        
    except RuntimeError as e:
        if "cannot be called from a running event loop" in str(e):
            print("🔧 Deepnote environment detected - using background thread")
            # Start in background thread
            def run_async():
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                try:
                    loop.run_until_complete(bot.start_bot())
                finally:
                    loop.close()
            
            thread = threading.Thread(target=run_async, daemon=True)
            thread.start()
            print("🔄 Bot started in background thread")
            
            # Keep the main thread alive
            try:
                while bot.cleanup_running:
                    time.sleep(10)
            except KeyboardInterrupt:
                print("\n🛑 Stopping bot...")
                asyncio.run(bot.stop_bot())
        else:
            raise e
    except Exception as e:
        print(f"❌ Unexpected error: {e}")

if __name__ == "__main__":
    # Install required packages if not already installed
    try:
        import pyrogram
        import pytz
    except ImportError:
        print("📦 Installing required packages...")
        import subprocess
        subprocess.check_call([sys.executable, "-m", "pip", "install", "pyrogram", "pytz", "tgcrypto"])
        print("✅ Packages installed successfully!")
    
    # Try to install nest_asyncio for better Deepnote compatibility
    try:
        import nest_asyncio
    except ImportError:
        print("🔧 Installing nest_asyncio for Deepnote compatibility...")
        import subprocess
        subprocess.check_call([sys.executable, "-m", "pip", "install", "nest_asyncio"])
        print("✅ nest_asyncio installed!")
    
    run_bot()
