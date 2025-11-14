import os
import json
import asyncio
from telethon import TelegramClient, events, errors
from telethon.tl.types import MessageEntityMentionName

#fixed
asyncio.set_event_loop(asyncio.new_event_loop())

# ----------------- CONFIG -----------------
API_ID = 30191201            
API_HASH = "5c87a8808e935cc3d97958d0bb24ff1f"  
OWNER_ID = 7207967584        
SESSION_NAME = "userbot_session"
MUTED_FILE = "muted.json"
# ------------------------------------------

# load/save muted list (set of user ids)
def load_muted():
    if not os.path.exists(MUTED_FILE):
        return set()
    with open(MUTED_FILE, "r") as f:
        try:
            arr = json.load(f)
            return set(int(x) for x in arr)
        except Exception:
            return set()

def save_muted(muted_set):
    with open(MUTED_FILE, "w") as f:
        json.dump(list(muted_set), f)

muted = load_muted()

client = TelegramClient(SESSION_NAME, API_ID, API_HASH)

# helper: resolve target user from reply / mention / username / id
async def resolve_target(event):
    # 1) if reply
    if event.is_reply:
        reply = await event.get_reply_message()
        if reply and reply.sender_id:
            return reply.sender_id, (await client.get_entity(reply.sender_id))
    # 2) check entities for mention with user id (MessageEntityMentionName)
    if event.message.entities:
        for ent in event.message.entities:
            if isinstance(ent, MessageEntityMentionName):
                uid = ent.user_id
                try:
                    user = await client.get_entity(uid)
                    return uid, user
                except Exception:
                    pass
    # 3) check text args: .gmute @username or .gmute 123456
    parts = event.raw_text.split(maxsplit=1)
    if len(parts) > 1:
        target_text = parts[1].strip()
        # sometimes people include extra text; take first token
        target_text = target_text.split()[0]
        # numeric id?
        if target_text.isdigit():
            try:
                uid = int(target_text)
                user = await client.get_entity(uid)
                return uid, user
            except Exception:
                return None, None
        # username form like @username or username
        if target_text.startswith("@"):
            target_text = target_text[1:]
        try:
            entity = await client.get_entity(target_text)
            return getattr(entity, "id", None), entity
        except Exception:
            return None, None
    return None, None

# send temporary feedback message and return it
async def reply_and_pin(event, text):
    msg = await event.reply(text)
    return msg

# Command: .gmute
@client.on(events.NewMessage(pattern=r'^\.gmute(?:\s|$)', func=lambda e: True))
async def gmute_handler(event):
    try:
        # only owner can use
        if event.sender_id != OWNER_ID:
            return
        target_id, user_entity = await resolve_target(event)
        if not target_id or not user_entity:
            await event.reply("Use reply or provide @username / user_id to gmute.")
            return
        if target_id == OWNER_ID:
            await event.reply("You can't gmute yourself.")
            return
        if target_id in muted:
            await event.reply(f"{user_entity.first_name} is already globally muted.")
            return
        muted.add(int(target_id))
        save_muted(muted)
        display = user_entity.first_name or (getattr(user_entity, "username", "User"))
        await event.reply(f"🔈 globally muted {display} 🔕")
    except Exception as ex:
        await event.reply(f"Error in .gmute: {ex}")
        # Command: .gunmute
@client.on(events.NewMessage(pattern=r'^\.gunmute(?:\s|$)', func=lambda e: True))
async def gunmute_handler(event):
    try:
        # only owner can use
        if event.sender_id != OWNER_ID:
            return
        target_id, user_entity = await resolve_target(event)
        if not target_id or not user_entity:
            await event.reply("Use reply or provide @username / user_id to gunmute.")
            return
        if int(target_id) not in muted:
            await event.reply(f"{user_entity.first_name} is not globally muted.")
            return
        muted.discard(int(target_id))
        save_muted(muted)
        display = user_entity.first_name or (getattr(user_entity, "username", "User"))
        await event.reply(f"🔈 globally unmuted {display} 🔕")
    except Exception as ex:
        await event.reply(f"Error in .gunmute: {ex}")

# Optional: .gmutedlist to show current list (owner only)
@client.on(events.NewMessage(pattern=r'^\.gmutedlist(?:\s|$)', func=lambda e: True))
async def gmuted_list(event):
    if event.sender_id != OWNER_ID:
        return
    if not muted:
        await event.reply("No one is globally muted.")
        return
    text = "Globally muted:\n"
    for uid in list(muted):
        try:
            ent = await client.get_entity(int(uid))
            name = ent.first_name or getattr(ent, "username", str(uid))
        except Exception:
            name = str(uid)
        text += f" - {name} [{uid}]\n"
    await event.reply(text)

# Listener: delete incoming messages from muted users
@client.on(events.NewMessage(incoming=True))
async def delete_from_muted(event):
    try:
        sender = event.sender_id
        if sender and int(sender) in muted:
            # Try to delete the message. This will succeed only if:
            # - you're admin with delete rights in the chat (for groups/channels), OR
            # - it's a private chat and you delete for yourself
            try:
                # event.delete() deletes current message
                await event.delete()
            except errors.rpcerrorlist.MessageDeleteForbiddenError:
                # No permission to delete other's messages in this chat
                # You can try client.delete_messages(chat, event.message.id) as another approach
                try:
                    await client.delete_messages(event.chat_id, [event.message.id])
                except Exception:
                    # optionally inform owner (but to avoid spam, we skip)
                    pass
            except Exception:
                # ignore other failures
                pass
    except Exception:
        pass

    # Global variables for reaction and tag tasks
react_task = None
tag_task = None
# Command: .all <message> - tag members one by one
@client.on(events.NewMessage(pattern=r'^\.all\s+(.+)$', func=lambda e: True))
async def tag_all_handler(event):
    global tag_task
    
    if event.sender_id != OWNER_ID:
        return
    
    if tag_task:
        await event.reply("Tagging already in progress. Use .cancel to stop.")
        return
    
    message_text = event.pattern_match.group(1)
    
    await event.reply("Starting to tag members one by one...")
    
    # Start tagging task
    tag_task = asyncio.create_task(tag_members_one_by_one(event.chat_id, message_text))

async def tag_members_one_by_one(chat_id, message_text):
    global tag_task
    try:
        participants = await client.get_participants(chat_id)
        for user in participants:
            if not user.bot and user.id != OWNER_ID:
                try:
                    await client.send_message(chat_id, f"[{user.first_name}](tg://user?id={user.id}) {message_text}")
                    await asyncio.sleep(2)  # Avoid flood
                except Exception:
                    pass
    except Exception:
        pass
    finally:
        tag_task = None

# Command: .stop - stop auto reaction
@client.on(events.NewMessage(pattern=r'^\.stop(?:\s|$)', func=lambda e: True))
async def stop_handler(event):
    global react_task
    
    if event.sender_id != OWNER_ID:
        return
    
    if react_task:
        react_task.cancel()
        react_task = None
        await event.reply("Auto reaction stopped.")
    else:
        await event.reply("No auto reaction running.")

# Command: .cancel - cancel tagging
@client.on(events.NewMessage(pattern=r'^\.cancel(?:\s|$)', func=lambda e: True))
async def cancel_handler(event):
    global tag_task
    
    if event.sender_id != OWNER_ID:
        return
    
    if tag_task:
        tag_task.cancel()
        tag_task = None
        await event.reply("Tagging cancelled.")
    else:
        await event.reply("No tagging in progress.")

        # Global variable for spam task
spam_task = None

# Command: .spam <message> - auto spam message
@client.on(events.NewMessage(pattern=r'^\.spam\s+(.+)$', func=lambda e: True))
async def spam_handler(event):
    global spam_task
    
    if event.sender_id != OWNER_ID:
        return
    
    if spam_task:
        await event.reply("Spam already running. Use .stopspam to stop.")
        return
    
    message_text = event.pattern_match.group(1)
    
    await event.reply("🚀 Spam started... Use .stopspam to stop")
    
    # Start spam task
    spam_task = asyncio.create_task(auto_spam(event.chat_id, message_text))

async def auto_spam(chat_id, message_text):
    global spam_task
    try:
        while True:
            await client.send_message(chat_id, message_text)
            await asyncio.sleep(1)  # 1 second delay
    except Exception:
        pass
    finally:
        spam_task = None

# Command: .stopspam - stop spam
@client.on(events.NewMessage(pattern=r'^\.stopspam(?:\s|$)', func=lambda e: True))
async def stop_spam_handler(event):
    global spam_task
    
    if event.sender_id != OWNER_ID:
        return
    
    if spam_task:
        spam_task.cancel()
        spam_task = None
        await event.reply("🛑 Spam stopped.")
    else:
        await event.reply("❌ No spam running.")

        # Command: .purge - delete messages from replied message to current
@client.on(events.NewMessage(pattern=r'^\.purge(?:\s|$)', func=lambda e: True))
async def purge_handler(event):
    if event.sender_id != OWNER_ID:
        return
    
    if not event.is_reply:
        await event.reply("❌ Reply to a message to start purge from there.")
        return
    
    try:
        start_message = await event.get_reply_message()
        start_id = start_message.id
        end_id = event.message.id
        
        await event.delete()  # Delete the purge command message
        
        message_ids = []
        current_id = start_id
        
        while current_id <= end_id:
            message_ids.append(current_id)
            current_id += 1
            # Telegram allows max 100 messages per delete request
            if len(message_ids) >= 100:
                await client.delete_messages(event.chat_id, message_ids)
                message_ids = []
                await asyncio.sleep(0.5)  # Avoid flood
        
        # Delete any remaining messages
        if message_ids:
            await client.delete_messages(event.chat_id, message_ids)
        
        # Send confirmation (it will be the last message)
        confirm_msg = await event.respond(f"✅ Purged {end_id - start_id + 1} messages")
        await asyncio.sleep(3)
        await confirm_msg.delete()
        
    except Exception as e:
        await event.reply(f"❌ Error during purge: {str(e)}")
from telethon import events
import requests, json

@client.on(events.NewMessage(pattern=r'\.num (\d+)'))
async def number_info(event):
    num = event.pattern_match.group(1)
    api = f"https://number-to-information.vercel.app/fetch?key=NO-LOVE&num={num}"
    try:
        data = requests.get(api).json()
        await event.reply(f"📱 Number Info:\n```{json.dumps(data, indent=2)}```")
    except Exception as e:
        await event.reply(f"❌ Error: {e}")

@client.on(events.NewMessage(pattern=r'\.vehicle (\S+)'))
async def vehicle_info(event):
    vehicle_no = event.pattern_match.group(1)
    api = f"https://vehicle-2-info.vercel.app/rose-x?vehicle_no={vehicle_no}"
    try:
        data = requests.get(api).json()
        await event.reply(f"🚗 Vehicle Info:\n```{json.dumps(data, indent=2)}```")
    except Exception as e:
        await event.reply(f"❌ Error: {e}")

@client.on(events.NewMessage(pattern=r'\.aadhar (\d{12})'))
async def aadhar_info(event):
    aadhaar = event.pattern_match.group(1)
    api = f"https://rose-x-tool.vercel.app/fetch?key=@Ros3_x&aadhaar={aadhaar}"
    try:
        data = requests.get(api).json()
        await event.reply(f"🪪 Aadhaar Info:\n```{json.dumps(data, indent=2)}```")
    except Exception as e:
        await event.reply(f"❌ Error: {e}")

# Start the client
async def main():
    print("Starting userbot...")
    await client.start()
    me = await client.get_me()
    print(f"Logged in as: {me.first_name} ({me.id})")
    print("Muted list:", muted)
    # run until disconnected
    await client.run_until_disconnected()

if __name__ == "__main__":
    try:
        client.loop.run_until_complete(main())
    except KeyboardInterrupt:
        print("Stopped by user.")