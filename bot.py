import os
import re
import json
from datetime import datetime
import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

# ============================================
# 환경 변수 로드
# ============================================
load_dotenv()

TOKEN = os.getenv("DISCORD_TOKEN")

# ============================================
# 설정값 (나중에 수정하기 쉽게 여기 모아둠)
# ============================================
BIRTH_YEAR_LIMIT = 2006  # 이 연도(포함) 이전 출생자만 가입 가능

SERVER_CONFIGS_FILE = "server_configs.json"  # 서버별 설정 저장 파일
REJECTED_USERS_FILE = "rejected_users.json"  # 거절 이력 저장 파일 (서버별로 구분됨)

APPROVE_EMOJI = "✅"
REJECT_EMOJI = "❌"

CONFIRM_KEYWORDS = ["네", "예", "확인", "동의", "ok", "Ok", "OK", "넵", "응"]

FORM_TEMPLATE = (
    "📋 **가입 양식**\n"
    "```\n"
    "닉네임 : \n"
    "출생년도 : \n"
    "가입 경로 : \n"
    "지인 닉네임 (해당시) : \n"
    "규칙 확인 : \n"
    "```\n"
    "※ 출생년도는 2자리(예: 06) 또는 4자리(예: 2006)로 작성해주세요.\n"
    "※ 규칙 확인 칸에는 규칙을 읽었다는 의미로 '네' 등으로 답변해주세요."
)

# ============================================
# 봇 설정
# ============================================
intents = discord.Intents.default()
intents.message_content = True
intents.members = True

bot = commands.Bot(command_prefix="!", intents=intents)


# ============================================
# 서버별 설정 관리 (파일 저장 - 봇 재시작해도 유지됨)
# ============================================
def load_all_configs() -> dict:
    if not os.path.exists(SERVER_CONFIGS_FILE):
        return {}
    try:
        with open(SERVER_CONFIGS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError):
        return {}


def save_all_configs(configs: dict):
    with open(SERVER_CONFIGS_FILE, "w", encoding="utf-8") as f:
        json.dump(configs, f, ensure_ascii=False, indent=2)


def get_server_config(guild_id: int) -> dict:
    """해당 서버의 설정값(join_channel_id, admin_channel_id, member_role_id)을 반환. 없으면 빈 dict."""
    configs = load_all_configs()
    return configs.get(str(guild_id), {})


def set_server_config(guild_id: int, key: str, value: int):
    configs = load_all_configs()
    guild_key = str(guild_id)
    if guild_key not in configs:
        configs[guild_key] = {}
    configs[guild_key][key] = value
    save_all_configs(configs)


def is_server_configured(guild_id: int) -> bool:
    """가입채널/관리자채널/멤버역할 3가지가 모두 설정되어 있는지 확인"""
    config = get_server_config(guild_id)
    required_keys = ["join_channel_id", "admin_channel_id", "member_role_id"]
    return all(key in config for key in required_keys)


# ============================================
# 거절 이력 관리 (서버별로 구분, 파일 저장)
# ============================================
def load_rejected_users() -> dict:
    """반환: {서버ID(str): [유저ID, ...]}"""
    if not os.path.exists(REJECTED_USERS_FILE):
        return {}
    try:
        with open(REJECTED_USERS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError):
        return {}


def save_rejected_user(guild_id: int, user_id: int):
    data = load_rejected_users()
    guild_key = str(guild_id)
    if guild_key not in data:
        data[guild_key] = []
    if user_id not in data[guild_key]:
        data[guild_key].append(user_id)
    with open(REJECTED_USERS_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def has_rejection_history(guild_id: int, user_id: int) -> bool:
    data = load_rejected_users()
    return user_id in data.get(str(guild_id), [])


# ============================================
# 양식 파싱 함수
# ============================================
def parse_form(content: str):
    """
    메시지에서 닉네임/출생년도/가입경로/지인닉네임/규칙확인 값을 추출.
    반환: (성공여부, 데이터 dict 또는 에러 메시지)
    """
    required_keys = ["닉네임", "출생년도", "가입 경로", "지인 닉네임", "규칙 확인"]
    data = {}

    for key in required_keys:
        # "키 : 값", "키: 값", "키 (부가설명) : 값" 형태를 모두 찾음
        # 키워드 뒤에 콜론이 나오기 전까지는 괄호 등 부가 설명이 와도 허용
        pattern = rf"{re.escape(key)}[^\n:：]*[:：]\s*(.+)"
        match = re.search(pattern, content)
        if not match:
            return False, f"'{key}' 항목을 찾을 수 없어요."
        value = match.group(1).strip()
        data[key] = value

    return True, data


def parse_birth_year(raw: str):
    """
    출생년도 입력값을 4자리 연도로 변환.
    - 4자리 숫자(1900~2099) -> 그대로 사용
    - 2자리 숫자 -> 현재 연도 뒷자리 기준으로 1900년대/2000년대 자동 판별
      (예: 2026년 기준 00~26 -> 2000~2026년대, 27~99 -> 1927~1999년대)
    - 그 외(예: '20살', '25세' 등 나이 표현) -> None (형식 오류)
    """
    raw = raw.strip()

    # 순수 숫자만 허용 (다른 문자가 섞이면 형식 오류로 간주, 예: '20살')
    if not re.fullmatch(r"\d{2}|\d{4}", raw):
        return None

    if len(raw) == 4:
        year = int(raw)
        if 1900 <= year <= 2099:
            return year
        return None

    if len(raw) == 2:
        two_digit = int(raw)
        current_year_2digit = datetime.now().year % 100
        if two_digit <= current_year_2digit:
            return 2000 + two_digit
        else:
            return 1900 + two_digit

    return None


def is_confirmed(raw: str) -> bool:
    raw = raw.strip()
    return any(keyword in raw for keyword in CONFIRM_KEYWORDS)


def find_duplicate_nickname(guild: discord.Guild, nickname: str, exclude_member_id: int):
    """
    서버 내 다른 멤버들의 표시이름(서버 닉네임 또는 username)과 대소문자 무시하고 비교.
    중복이면 해당 멤버 객체를, 없으면 None을 반환.
    exclude_member_id: 작성자 본인은 비교에서 제외.
    """
    target = nickname.strip().lower()
    if not target:
        return None

    for member in guild.members:
        if member.id == exclude_member_id or member.bot:
            continue
        display_name = member.display_name.strip().lower()
        if display_name == target:
            return member

    return None


def parse_footer(footer_text: str):
    """
    "유저ID:123|스레드ID:456|닉네임:짹" 형태의 footer 문자열을 파싱.
    반환: dict 또는 None (파싱 실패시)
    """
    try:
        parts = dict(item.split(":", 1) for item in footer_text.split("|"))
        return {
            "user_id": int(parts["유저ID"]),
            "thread_id": int(parts["스레드ID"]),
            "nickname": parts.get("닉네임", ""),
        }
    except (ValueError, KeyError):
        return None


async def apply_nickname(member: discord.Member, nickname: str, reply_channel=None):
    """양식에 적은 닉네임으로 서버 별명을 변경 시도"""
    if not nickname:
        return
    try:
        await member.edit(nick=nickname)
    except discord.Forbidden:
        if reply_channel:
            await reply_channel.send(
                "⚠️ 봇 권한 부족으로 닉네임(별명) 자동 변경에 실패했어요. "
                "(봇 역할이 내 역할보다 아래에 있을 수 있어요) 관리자에게 문의해주세요."
            )


# ============================================
# 슬래시 커맨드: 서버별 설정
# ============================================
설정 = app_commands.Group(name="설정", description="가입 승인 봇 설정")


@설정.command(name="가입채널", description="신규 가입 신청서를 작성할 채널을 지정합니다.")
@app_commands.checks.has_permissions(administrator=True)
async def 설정_가입채널(interaction: discord.Interaction, 채널: discord.TextChannel):
    set_server_config(interaction.guild_id, "join_channel_id", 채널.id)
    await interaction.response.send_message(f"✅ 가입 채널이 {채널.mention} (으)로 설정되었어요.", ephemeral=True)


@설정.command(name="관리자채널", description="가입 신청을 검토할 관리자 채널을 지정합니다.")
@app_commands.checks.has_permissions(administrator=True)
async def 설정_관리자채널(interaction: discord.Interaction, 채널: discord.TextChannel):
    set_server_config(interaction.guild_id, "admin_channel_id", 채널.id)
    await interaction.response.send_message(f"✅ 관리자 채널이 {채널.mention} (으)로 설정되었어요.", ephemeral=True)


@설정.command(name="멤버역할", description="승인 시 부여할 멤버 역할을 지정합니다.")
@app_commands.checks.has_permissions(administrator=True)
async def 설정_멤버역할(interaction: discord.Interaction, 역할: discord.Role):
    set_server_config(interaction.guild_id, "member_role_id", 역할.id)
    await interaction.response.send_message(f"✅ 멤버 역할이 {역할.mention} (으)로 설정되었어요.", ephemeral=True)


@설정.command(name="운영진역할추가", description="가입 신청 스레드를 볼 수 있는 운영진 역할을 추가합니다. (여러 개 등록 가능)")
@app_commands.checks.has_permissions(administrator=True)
async def 설정_운영진역할추가(interaction: discord.Interaction, 역할: discord.Role):
    config = get_server_config(interaction.guild_id)
    staff_role_ids = config.get("staff_role_ids", [])
    if 역할.id in staff_role_ids:
        await interaction.response.send_message(f"⚠️ {역할.mention} 은(는) 이미 등록되어 있어요.", ephemeral=True)
        return
    staff_role_ids.append(역할.id)
    set_server_config(interaction.guild_id, "staff_role_ids", staff_role_ids)
    await interaction.response.send_message(f"✅ {역할.mention} 역할이 운영진으로 등록되었어요. (가입 신청 스레드를 볼 수 있어요)", ephemeral=True)


@설정.command(name="운영진역할제거", description="등록된 운영진 역할을 제거합니다.")
@app_commands.checks.has_permissions(administrator=True)
async def 설정_운영진역할제거(interaction: discord.Interaction, 역할: discord.Role):
    config = get_server_config(interaction.guild_id)
    staff_role_ids = config.get("staff_role_ids", [])
    if 역할.id not in staff_role_ids:
        await interaction.response.send_message(f"⚠️ {역할.mention} 은(는) 등록되어 있지 않아요.", ephemeral=True)
        return
    staff_role_ids.remove(역할.id)
    set_server_config(interaction.guild_id, "staff_role_ids", staff_role_ids)
    await interaction.response.send_message(f"✅ {역할.mention} 역할이 운영진에서 제거되었어요.", ephemeral=True)


@설정.command(name="확인", description="현재 설정값을 확인합니다.")
@app_commands.checks.has_permissions(administrator=True)
async def 설정_확인(interaction: discord.Interaction):
    config = get_server_config(interaction.guild_id)
    guild = interaction.guild

    join_channel = guild.get_channel(config.get("join_channel_id")) if config.get("join_channel_id") else None
    admin_channel = guild.get_channel(config.get("admin_channel_id")) if config.get("admin_channel_id") else None
    member_role = guild.get_role(config.get("member_role_id")) if config.get("member_role_id") else None
    staff_role_ids = config.get("staff_role_ids", [])
    staff_roles = [guild.get_role(rid) for rid in staff_role_ids]
    staff_roles = [r for r in staff_roles if r is not None]

    embed = discord.Embed(title="⚙️ 현재 설정값", color=discord.Color.blurple())
    embed.add_field(name="가입 채널", value=join_channel.mention if join_channel else "❌ 미설정", inline=False)
    embed.add_field(name="관리자 채널", value=admin_channel.mention if admin_channel else "❌ 미설정", inline=False)
    embed.add_field(name="멤버 역할", value=member_role.mention if member_role else "❌ 미설정", inline=False)
    embed.add_field(
        name="운영진 역할 (가입 스레드 열람 가능, 선택사항)",
        value=", ".join(r.mention for r in staff_roles) if staff_roles else "등록된 역할 없음 (서버 관리자만 볼 수 있어요)",
        inline=False,
    )

    if is_server_configured(interaction.guild_id):
        embed.add_field(name="상태", value="🟢 설정 완료 - 봇이 정상 작동 중이에요.", inline=False)
    else:
        embed.add_field(name="상태", value="🔴 설정 미완료 - 위 3가지를 모두 설정해야 봇이 동작해요.", inline=False)

    await interaction.response.send_message(embed=embed, ephemeral=True)


@설정_가입채널.error
@설정_관리자채널.error
@설정_멤버역할.error
@설정_운영진역할추가.error
@설정_운영진역할제거.error
@설정_확인.error
async def 설정_명령어_에러(interaction: discord.Interaction, error: app_commands.AppCommandError):
    if isinstance(error, app_commands.MissingPermissions):
        await interaction.response.send_message(
            "⚠️ 이 명령어는 서버 관리자 권한이 있는 사람만 사용할 수 있어요.", ephemeral=True
        )
    else:
        await interaction.response.send_message(f"⚠️ 오류가 발생했어요: {error}", ephemeral=True)


bot.tree.add_command(설정)


# ============================================
# 이벤트: 신규 유저 입장
# ============================================
@bot.event
async def on_member_join(member: discord.Member):
    if not is_server_configured(member.guild.id):
        return  # 설정 안 끝났으면 아무것도 안 함

    config = get_server_config(member.guild.id)
    channel = bot.get_channel(config["join_channel_id"])
    if channel is None:
        return

    # 이전에 보낸 환영 메시지가 있으면 삭제 (가입채널에는 항상 최신 환영메시지 1개만 남도록)
    last_msg_id = config.get("last_welcome_message_id")
    if last_msg_id:
        try:
            old_msg = await channel.fetch_message(last_msg_id)
            await old_msg.delete()
        except (discord.NotFound, discord.Forbidden):
            pass  # 이미 삭제됐거나 권한 없으면 그냥 넘어감

    welcome_text = (
        f"{member.mention}님, 환영합니다! 🎉\n"
        f"아래 양식에 맞게 작성해주시면 관리자 확인 후 승인됩니다.\n\n"
        f"{FORM_TEMPLATE}"
    )
    new_msg = await channel.send(welcome_text)

    # 새로 보낸 메시지 ID를 저장해서, 다음 신규 유저 입장 시 이걸 삭제할 수 있도록 함
    set_server_config(member.guild.id, "last_welcome_message_id", new_msg.id)


# ============================================
# 이벤트: 메시지 감지 (가입 채널 + 가입 스레드)
# ============================================
@bot.event
async def on_message(message: discord.Message):
    # 봇 자신의 메시지는 무시
    if message.author.bot:
        return

    # DM 등 서버 밖 메시지는 무시
    if message.guild is None:
        return

    # 설정 안 끝난 서버는 아무것도 안 함 (조용히 무시)
    if not is_server_configured(message.guild.id):
        await bot.process_commands(message)
        return

    config = get_server_config(message.guild.id)
    join_channel_id = config["join_channel_id"]

    is_join_channel = message.channel.id == join_channel_id
    is_join_thread = (
        isinstance(message.channel, discord.Thread)
        and message.channel.parent_id == join_channel_id
    )

    # 가입 채널/가입 스레드가 아니면 일반 명령어 처리만 하고 종료
    if not is_join_channel and not is_join_thread:
        await bot.process_commands(message)
        return

    # 가입 채널에 첫 메시지를 쓴 경우 -> 비공개 스레드 자동 생성 후 그 안에서 처리
    if is_join_channel:
        original_content = message.content
        author = message.author

        # 비공개 스레드는 메시지에 연결해서 만들 수 없으므로, 채널에서 직접 생성
        thread = await message.channel.create_thread(
            name=f"{author.display_name}님의 가입신청",
            type=discord.ChannelType.private_thread,
        )

        # 다른 유저가 가입채널에서 신청 내용을 보지 못하도록 원본 메시지는 삭제
        try:
            await message.delete()
        except (discord.NotFound, discord.Forbidden):
            pass

        # 신청자를 스레드에 추가하고, 작성했던 내용을 스레드 안에 옮겨 보여줌
        await thread.add_user(author)

        # 서버 관리자 권한(Administrator) 보유자 + 등록된 운영진 역할 보유자를 스레드에 자동 초대
        staff_role_ids = set(config.get("staff_role_ids", []))
        invited_ids = set()
        for guild_member in message.guild.members:
            if guild_member.bot:
                continue
            has_admin = guild_member.guild_permissions.administrator
            has_staff_role = any(role.id in staff_role_ids for role in guild_member.roles)
            if has_admin or has_staff_role:
                if guild_member.id in invited_ids:
                    continue
                try:
                    await thread.add_user(guild_member)
                    invited_ids.add(guild_member.id)
                except discord.HTTPException:
                    pass

        await thread.send(f"{author.mention}\n{original_content}")

        await process_application_content(original_content, author, message.guild, thread, config)
        return

    # 이미 스레드 안에서 재작성하는 경우 -> 같은 스레드에서 처리
    if is_join_thread:
        await process_application_content(message.content, message.author, message.guild, message.channel, config)
        return


async def process_application_content(content: str, author: discord.Member, guild: discord.Guild, reply_channel, config: dict):
    """
    가입 양식 메시지를 검증하고, 결과에 따라 안내/자동승인/관리자포워딩을 처리.
    content: 유저가 작성한 양식 원문
    author: 작성자
    guild: 서버
    reply_channel: 답장을 보낼 채널(스레드)
    config: 이 서버의 설정값 dict
    """
    guild_id = guild.id

    # 1) 형식 파싱
    success, result = parse_form(content)
    if not success:
        await reply_channel.send(
            f"⚠️ 양식 형식이 올바르지 않아요. ({result})\n"
            f"아래 양식을 그대로 복사해서 다시 작성해주세요.\n\n{FORM_TEMPLATE}"
        )
        # 형식이 아예 안 맞으면 관리자에게 보낼 정보가 부족하므로 여기서 종료
        save_rejected_user(guild_id, author.id)
        return

    data = result
    errors = []

    # 2) 출생년도 검증
    birth_year = parse_birth_year(data["출생년도"])
    if birth_year is None:
        errors.append("출생년도는 숫자 2자리(예: 06) 또는 4자리(예: 2006)로만 입력해주세요.")
    elif birth_year > BIRTH_YEAR_LIMIT:
        errors.append(f"{BIRTH_YEAR_LIMIT}년생 이상(성인)만 가입 가능합니다.")

    # 3) 규칙 확인 검증
    if not is_confirmed(data["규칙 확인"]):
        errors.append("규칙 확인 항목에 '네' 등으로 확인 의사를 작성해주세요.")

    # 4) 닉네임/가입경로 빈 값 체크 + 닉네임 중복 체크
    if not data["닉네임"]:
        errors.append("닉네임을 입력해주세요.")
    else:
        duplicate_member = find_duplicate_nickname(guild, data["닉네임"], author.id)
        if duplicate_member is not None:
            errors.append(f"'{data['닉네임']}' 닉네임은 이미 사용 중이에요. 다른 닉네임으로 작성해주세요.")
    if not data["가입 경로"]:
        errors.append("가입 경로를 입력해주세요.")

    if errors:
        error_text = "\n".join(f"- {e}" for e in errors)
        await reply_channel.send(
            f"⚠️ 작성하신 내용을 다시 확인해주세요.\n{error_text}\n\n"
            f"수정 후 다시 작성해주시면 됩니다."
        )
        # 거절 이력 저장 (이후 재작성해서 통과해도 자동승인 안 되도록)
        save_rejected_user(guild_id, author.id)
        # 형식/조건 위반이어도 관리자 채널로 포워딩 (최종 판단은 관리자가)
        await forward_to_admin(author, guild, data, birth_year, errors, reply_channel, config, auto_approved=False)
        return

    # 5) 형식은 정상 -> 과거 거절 이력이 있으면 자동승인 보류, 없으면 즉시 자동승인
    if has_rejection_history(guild_id, author.id):
        await reply_channel.send(
            "✅ 양식은 정상적으로 작성되었어요.\n"
            "다만 이전에 작성 과정에서 수정 이력이 있어 관리자 확인 후 승인됩니다. 잠시만 기다려주세요!"
        )
        await forward_to_admin(author, guild, data, birth_year, errors=None, reply_channel=reply_channel, config=config, auto_approved=False)
        return

    await forward_to_admin(author, guild, data, birth_year, errors=None, reply_channel=reply_channel, config=config, auto_approved=True)
    await auto_assign_role(author, guild, reply_channel, data.get("닉네임", "").strip(), config)


async def auto_assign_role(author: discord.Member, guild: discord.Guild, reply_channel, nickname: str, config: dict):
    """양식이 정상이고 거절 이력이 없으면 관리자 확인 없이 바로 멤버 역할 부여 + 닉네임 변경"""
    role = guild.get_role(config["member_role_id"])

    if role is None:
        await reply_channel.send("⚠️ 멤버 역할을 찾을 수 없어요. 관리자에게 문의해주세요.")
        return

    try:
        await author.add_roles(role)
    except discord.Forbidden:
        await reply_channel.send("⚠️ 봇 권한 부족으로 역할을 부여하지 못했어요. 관리자에게 문의해주세요.")
        return

    await apply_nickname(author, nickname, reply_channel)

    await reply_channel.send(f"✅ 승인 완료! {role.mention} 역할이 부여되었습니다. 환영합니다! 🎉")


async def forward_to_admin(author: discord.Member, guild: discord.Guild, data: dict, birth_year, errors, reply_channel, config: dict, auto_approved: bool = False):
    admin_channel = bot.get_channel(config["admin_channel_id"])
    if admin_channel is None:
        return

    guild_id = guild.id
    has_history = has_rejection_history(guild_id, author.id)

    if auto_approved:
        status = "🔵 자동 승인됨 (양식 정상)"
    elif errors:
        status = "🟡 확인 필요 (형식/조건 위반 있음)"
    elif has_history:
        status = "🟠 확인 필요 (이전 수정 이력 있음 - 재확인 권장)"
    else:
        status = "🟢 정상 접수"

    embed = discord.Embed(
        title="신규 가입 신청",
        description=status,
        color=discord.Color.blue() if auto_approved else (discord.Color.orange() if errors else discord.Color.green()),
    )
    embed.add_field(name="유저", value=f"{author.mention} ({author})", inline=False)
    embed.add_field(name="가입 스레드", value=f"[바로가기]({reply_channel.jump_url})", inline=False)
    embed.add_field(name="닉네임", value=data.get("닉네임", "-"), inline=True)
    embed.add_field(
        name="출생년도",
        value=f"{birth_year}년" if birth_year else f"입력값: {data.get('출생년도', '-')} (형식 오류)",
        inline=True,
    )
    embed.add_field(name="가입 경로", value=data.get("가입 경로", "-"), inline=True)
    embed.add_field(name="지인 닉네임", value=data.get("지인 닉네임", "-") or "없음", inline=True)
    embed.add_field(name="규칙 확인", value=data.get("규칙 확인", "-"), inline=True)

    if errors:
        embed.add_field(name="⚠️ 문제점", value="\n".join(f"- {e}" for e in errors), inline=False)
    elif has_history and not auto_approved:
        embed.add_field(
            name="⚠️ 참고",
            value="이 유저는 이전에 양식 작성에서 오류/거절 이력이 있어요. 내용을 한 번 더 확인해주세요.",
            inline=False,
        )

    if auto_approved:
        embed.add_field(
            name="안내",
            value="양식이 정상이라 역할이 자동으로 부여됐어요. (이 기록은 참고용입니다)",
            inline=False,
        )
    else:
        embed.add_field(
            name="처리 방법",
            value=f"승인하려면 {APPROVE_EMOJI} 리액션을 눌러주세요.",
            inline=False,
        )
    nickname_value = data.get("닉네임", "").strip()
    embed.set_footer(text=f"유저ID:{author.id}|스레드ID:{reply_channel.id}|닉네임:{nickname_value}")

    sent = await admin_channel.send(embed=embed)

    # 자동 승인된 건은 리액션(승인 버튼) 안 달아도 됨 - 이미 처리됐으니까
    if not auto_approved:
        await sent.add_reaction(APPROVE_EMOJI)
        await sent.add_reaction(REJECT_EMOJI)


# ============================================
# 이벤트: 관리자 리액션 감지
# ============================================
@bot.event
async def on_raw_reaction_add(payload: discord.RawReactionActionEvent):
    if payload.guild_id is None:
        return

    if not is_server_configured(payload.guild_id):
        return

    config = get_server_config(payload.guild_id)

    if payload.channel_id != config["admin_channel_id"]:
        return

    if str(payload.emoji) != APPROVE_EMOJI:
        return

    guild = bot.get_guild(payload.guild_id)
    if guild is None:
        return

    reactor = guild.get_member(payload.user_id)
    if reactor is None or reactor.bot:
        return

    channel = guild.get_channel(payload.channel_id)
    msg = await channel.fetch_message(payload.message_id)

    if not msg.embeds:
        return

    embed = msg.embeds[0]

    # 이미 승인 처리된 건지 확인 (중복 방지)
    if embed.title and "[승인 완료]" in embed.title:
        return

    # footer에서 유저ID/스레드ID/닉네임 추출
    if not embed.footer or not embed.footer.text:
        await channel.send("⚠️ 처리에 필요한 정보(footer)를 찾을 수 없어요.")
        return

    parsed = parse_footer(embed.footer.text)
    if parsed is None:
        await channel.send("⚠️ footer 정보 파싱에 실패했어요. 수동으로 역할을 부여해주세요.")
        return

    user_id = parsed["user_id"]
    thread_id = parsed["thread_id"]
    nickname = parsed["nickname"]

    member = guild.get_member(user_id)
    if member is None:
        await channel.send("⚠️ 해당 유저를 서버에서 찾을 수 없어요. (이미 나갔을 수 있어요)")
        return

    role = guild.get_role(config["member_role_id"])
    if role is None:
        await channel.send("⚠️ 멤버 역할을 찾을 수 없어요. 설정을 확인해주세요.")
        return

    await member.add_roles(role)

    # 스레드 찾기 (캐시에 없으면 직접 조회, 아카이브 상태면 해제 시도)
    thread = guild.get_thread(thread_id)
    if thread is None:
        try:
            fetched = await bot.fetch_channel(thread_id)
            if isinstance(fetched, discord.Thread):
                thread = fetched
        except Exception:
            thread = None

    # 아카이브된 스레드면 메시지를 보낼 수 있도록 잠금 해제
    if thread is not None and thread.archived:
        try:
            await thread.edit(archived=False)
        except discord.Forbidden:
            pass

    # 닉네임 자동 변경 (실패 메시지는 관리자채널로 고정)
    await apply_nickname(member, nickname, channel)

    # 임베드 제목 수정해서 중복 승인 방지 표시
    new_embed = embed.copy()
    new_embed.title = f"[승인 완료] {embed.title}"
    new_embed.color = discord.Color.blue()
    await msg.edit(embed=new_embed)

    await channel.send(f"✅ {member.mention}님 승인 완료! ({reactor.display_name}님이 승인)")

    # 해당 유저의 가입 스레드에 환영 메시지 전송 (+ 승인한 관리자도 비공개 스레드에 초대)
    if thread is not None:
        try:
            if isinstance(thread, discord.Thread) and thread.is_private():
                await thread.add_user(reactor)
            await thread.send(f"🎉 {member.mention}님, 승인되었습니다! 환영합니다.")
        except (discord.Forbidden, discord.HTTPException) as e:
            await channel.send(f"⚠️ 스레드에 환영 메시지 전송 실패: {e}")
    else:
        await channel.send("⚠️ 가입 스레드를 찾을 수 없어 환영 메시지를 스레드에 보내지 못했어요.")


# ============================================
# 봇 실행
# ============================================
@bot.event
async def on_ready():
    try:
        synced = await bot.tree.sync()
        print(f"슬래시 커맨드 {len(synced)}개 동기화 완료")
    except Exception as e:
        print(f"슬래시 커맨드 동기화 실패: {e}")
    print(f"✅ {bot.user} 로그인 완료! (현재 {len(bot.guilds)}개 서버에서 작동 중)")


bot.run(TOKEN)