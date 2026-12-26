"""Launch the Windows bridge, refresh authorized models and register them in BeefTV."""
import argparse
import asyncio
from contextlib import ExitStack
from getpass import getpass
import os
from pathlib import Path
import secrets
import sys

from integration import beeftv as bt
from integration.ledger import CanvasLedger
from integration.assistant import install_assistant, workspace_folder
from integration.local import api_server, home, instance_lock, protected_read, protected_write, reserve, serving
from pricing.build import build

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT / "jimeng"), str(ROOT / "apijd")]
GROUPS = ("image", "product", "upscale", "mj", "seconds", "clip", "tools", "voice", "music")


def credentials(saved, change):
    env = {key: os.environ[key] for key in ("BEEFTV_CLIENT_ID", "BEEFTV_CLIENT_TOKEN_FILE",
                                              "BEEFTV_CLIENT_TOKEN") if os.environ.get(key)}
    if env.get("BEEFTV_CLIENT_ID") and len(env) > 1:
        return env
    if not change and saved.get("client"):
        return saved["client"]
    print("请在 BeefTV 侧栏的 BeefTV MCP 新建一个读写连接。")
    client = input("输入 BEEFTV_CLIENT_ID" + ("（回车沿用）" if saved.get("client") else "") + "  ").strip()
    if not client and saved.get("client"):
        return saved["client"]
    password = getpass("输入 BEEFTV_CLIENT_TOKEN（输入时隐藏）  ").strip()
    if not client or not password:
        raise bt.SetupError("请填写完整的 BeefTV 连接信息。")
    saved["client"] = {"BEEFTV_CLIENT_ID": client, "BEEFTV_CLIENT_TOKEN": password}
    return saved["client"]


def choose_sources(settings, previous, change):
    if not change and settings.get("sources"):
        sources = settings["sources"]
        keys = previous.get("keys", {})
    else:
        print("\n选择要接入的渠道\n  1  即梦会员\n  2  APIJD 中转站\n  3  两者都用")
        selection = input("输入 1、2 或 3  ").strip()
        sources = {"1": ["jimeng"], "2": ["apijd"], "3": ["jimeng", "apijd"]}.get(selection)
        if not sources:
            raise bt.SetupError("请选择至少一种渠道。")
        keys = dict(previous.get("keys", {}))
        if "apijd" in sources:
            print("按需填写你自己的 APIJD 密钥。回车跳过或沿用，输入 - 清除对应项。")
            for kind, name in (("image", "生图"), ("video", "视频"), ("audio", "音频")):
                value = getpass(name + ("（已保存）" if kind in keys else "") + "  ").strip()
                if value == "-":
                    keys.pop(kind, None)
                elif value:
                    keys[kind] = value
    if "apijd" in sources and not keys:
        raise bt.SetupError("APIJD 至少需要一个有效密钥。")
    return sources, keys


def member_models():
    import dreamina
    import catalog
    import member
    try:
        member.bind_current()
    except dreamina.Problem as exc:
        if exc.error.get("code") == "cli_missing":
            raise bt.SetupError("请安装官方即梦画布 CLI，或设置 DREAMINA_CLI 为可执行文件路径。") from None
        if not exc.error.get("requires_login") and exc.error.get("code") not in ("account_changed", "personal_space_required"):
            raise bt.SetupError(exc.error["message"]) from None
        print("请在 BeefTV 左侧的「即梦账号」页登录，浏览器授权完成后会自动同步。")
        return {}, {}
    try:
        profiles, specs = catalog.discover()
    except dreamina.Problem as exc:
        raise bt.SetupError(exc.error["message"]) from None
    if not profiles:
        raise bt.SetupError("即梦没有返回可用的图片或视频模型。")
    return profiles, specs


def api_models(keys, existing):
    from sync import sync
    tokens = dict(existing.get("tokens", {}))
    for group in GROUPS:
        if not tokens.get(group):
            tokens[group] = secrets.token_urlsafe(36)
    try:
        info = sync(keys, tokens)
    except Exception as exc:
        raise bt.SetupError("APIJD 授权或模型同步失败，请核对密钥、网络或站方目录。" +
                            " 错误类型 " + type(exc).__name__) from None
    if not info.get("channels"):
        raise bt.SetupError("当前 APIJD 密钥没有返回已适配且能定价的模型。")
    if info.get("skipped"):
        print("暂未适配或缺少报价的型号已跳过，共", len(info["skipped"]), "项。")
    return info, {"keys": keys, "tokens": tokens}


async def configure(root, state, change, check_only, stack):
    settings_path = root / "settings.dpapi"
    key_path = root / "apijd" / "accounts.dpapi"
    cli = bt.find_cli()
    client = credentials(state, change)
    print("正在核对本机 BeefTV 连接…")
    running = []
    async with bt.workspace(cli, client) as call:
        snapshot = await call("workspace_channel_list")
        print("已连接 BeefTV。")
        if check_only:
            print("本机工作区共有", len(snapshot["channels"]), "个渠道。连接检查通过。")
            return []
        previous = protected_read(key_path)
        sources, keys = choose_sources(state, previous, change)
        folder = workspace_folder(client)
        env = dict(client)
        if folder:
            env["BEEFTV_DATA_DIR"] = str(folder)
        ledger = CanvasLedger(cli, env, root / "billing", (lambda: keys) if "apijd" in sources else None)
        ports = {"jimeng": 17891, "apijd": 17892}
        listeners = {key: stack.enter_context(reserve(ports[key])) for key in sources}
        channels, tokens, manifests = [], {}, []
        profiles, specs, prices = {}, {}, {}
        if "jimeng" in sources:
            profiles, specs = member_models()
            import bridge
            from integration.recovery import find_video, recover
            def member_state():
                space = bridge.member.bind_current()
                return bridge.DATA, space["owner"], space["credits"]

            ledger.member = member_state
            bridge.accounts.ledger = ledger
            bridge.accounts.find_video = lambda body: find_video(cli, client, body)
            bridge.api.retrieval.reconnect = lambda job, files, manual=False: recover(
                cli, client, job, files, manual=manual)
            manifests.append(await bt.video_manifest(call))
            if profiles:
                channels.append(bt.jimeng_channel(profiles))
                tokens["jimeng-local"] = bridge.api.API_KEY
            running.append(stack.enter_context(serving(bridge.server, listeners["jimeng"])))
        if "apijd" in sources:
            print("正在读取 APIJD 的授权模型及公开定价…")
            info, account = api_models(keys, previous)
            import station
            manifests.append(info["manifest"])
            channels.extend(info["channels"])
            prices = info["rates"]
            for channel in info["channels"]:
                tokens[channel["id"]] = account["tokens"][channel["id"].removeprefix("apijd-")]
            application = station.create_app(account, station.read_catalog(),
                                             ledger=None if "jimeng" in sources else ledger)
            running.append(stack.enter_context(serving(api_server(application), listeners["apijd"])))
        package = build(root / "pricing", profiles, specs, prices, member="jimeng" in sources)
        state["sources"] = sources

        def save():
            protected_write(settings_path, state)

        if "apijd" in sources:
            protected_write(key_path, account)
        await bt.install(call, channels, tokens, manifests, package, state, save)
        save()
        try:
            if not folder or not install_assistant(folder):
                print("请按 README 中的助手配置说明合并本地偏好。")
        except (OSError, ValueError):
            print("助手偏好需要手动合并，详见 README。")
        if "jimeng" in sources:
            other = [ch for ch in channels if ch["id"] != "jimeng-local"]

            async def resync(updated, definitions):
                proposed = bt.jimeng_channel(updated)
                all_tokens = {**tokens, "jimeng-local": bridge.api.API_KEY}
                async with bt.workspace(cli, client) as request:
                    snapshot = await request("workspace_channel_list")
                    row = next((ch for ch in snapshot["channels"] if ch["id"] == "jimeng-local"), {})
                    package = build(root / "pricing", updated, definitions, prices, member=True)
                    await bt.install(request, [proposed, *other], all_tokens, manifests, package, state, save)
                    save()
                    return not bt.matches(row, proposed)

            bridge.accounts.sync_models = lambda updated, definitions: asyncio.run(resync(updated, definitions))
        print("\n已同步至 BeefTV")
        for channel in channels:
            print("  " + channel["name"], len(channel["models"]), "个模型")
    return running


def launch():
    parser = argparse.ArgumentParser()
    parser.add_argument("--configure", action="store_true", help="选择渠道或更改连接")
    parser.add_argument("--check", action="store_true", help="仅读取 BeefTV 连接状态")
    args = parser.parse_args()
    path = home()
    with instance_lock(path), ExitStack() as stack:
        state = protected_read(path / "settings.dpapi")
        threads = asyncio.run(configure(path, state, args.configure, args.check, stack))
        if args.check:
            return
        from scripts.update import notify
        notify()
        print("\n请在 BeefTV 的模型菜单选择对应渠道。生成期间请保持这个窗口打开。")
        print("可在「即梦账号」页查看积分与模型。APIJD 按你在中转站的账户结算。")
        has_member = "jimeng" in state["sources"]
        options = "P 打开即梦设置，" if has_member else ""
        while all(t.is_alive() for t in threads):
            answer = input("输入 " + options + "Q 退出本机服务  ").strip().lower()
            if has_member and answer == "p":
                import bridge
                bridge.open_panel()
            if answer == "q":
                return
        raise bt.SetupError("本机服务已停止，请重新启动。")


if __name__ == "__main__":
    try:
        launch()
    except bt.SetupError as error:
        print("\n" + str(error))
        sys.exit(1)
    except (KeyboardInterrupt, EOFError):
        print("\n正在退出。")
    except Exception as error:
        # Keep secrets out of CLI exception output even if upstream error bodies echo headers.
        print("启动未完成。请检查 BeefTV 是否运行、即梦是否已登录，以及本机连接。")
        print("错误类型", type(error).__name__)
        sys.exit(1)
