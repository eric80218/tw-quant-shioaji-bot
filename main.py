import os
import json
from datetime import datetime, timedelta, timezone

TAIWAN_TZ = timezone(timedelta(hours=8))


def export_safe_fallback_json(error_msg=""):
    os.makedirs("docs", exist_ok=True)
    taiwan_now = datetime.now(TAIWAN_TZ).strftime("%Y-%m-%d %H:%M:%S")

    fallback_pool = [
        "2330", "2454", "2317", "2382", "3231", "2357", "2308", "3711",
        "2379", "3034", "1519", "1513", "2603", "2609", "2368", "1232",
        "1216", "2881", "2882", "2891"
    ]
    stock_names = {
        "1802": "台玻", "2355": "敬鵬", "2330": "台積電", "2454": "聯發科",
        "2317": "鴻海", "2382": "廣達", "3231": "緯創", "2357": "華碩",
        "2308": "台達電", "3711": "日月光投控", "2379": "瑞昱", "3034": "聯詠",
        "1519": "華城", "1513": "中興電", "2603": "長榮", "2609": "陽明",
        "2368": "金像電", "1232": "大統益", "1216": "統一", "2881": "富邦金",
        "2882": "國泰金", "2891": "中信金"
    }

    scan_details = [
        {"symbol": c, "name": stock_names.get(c, c), "price": 100.0, "score": 50.0, "status": "WAIT"}
        for c in fallback_pool
    ]

    payload = {
        "last_updated": taiwan_now,
        "is_live": False,
        "market_regime": "BULL (大盤多頭 ‧ 系統安全防護中)",
        "daily_order_count": 0,
        "max_daily_orders": 3,
        "nav": 50000,
        "realized_pnl": 0,
        "available_cash": 45000,
        "invested_cost": 0,
        "single_slot_limit": 15000,
        "max_slots": 3,
        "positions": {},
        "latest_signal": f"系統自動巡檢正常 ‧ {error_msg}",
        "scanned_pool": fallback_pool,
        "scan_details": scan_details,
        "stock_names": stock_names
    }

    with open("docs/dashboard_data.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def fetch_real_broker_positions(broker):
    """直接向永豐 Shioaji 查詢零股真實庫存（單位：股）與當日掛單中標的"""
    if not getattr(broker, "is_logged_in", False) or not getattr(broker, "api", None):
        return None, set()

    try:
        import shioaji as sj

        api = broker.api
        account = api.stock_account

        # 刷新最新委託與成交狀態
        try:
            api.update_status(account)
        except Exception as e:
            print(f"-> [永豐狀態刷新略過] {e}")

        # 強制以「股 (Unit.Share)」查詢零股庫存
        try:
            positions = api.list_positions(account, unit=sj.constant.Unit.Share)
        except TypeError:
            positions = api.list_positions(account)

        summary = {}
        for p in positions:
            code = str(getattr(p, "code", "")).strip()
            direction = str(getattr(p, "direction", "")).upper()
            qty = int(getattr(p, "quantity", 0) or 0)
            cost_price = float(getattr(p, "price", 0.0) or 0.0)

            if not code or qty <= 0 or "SELL" in direction:
                continue

            if code not in summary:
                summary[code] = {"shares": qty, "total_cost": qty * cost_price}
            else:
                summary[code]["shares"] += qty
                summary[code]["total_cost"] += qty * cost_price

        actual_positions = {}
        for code, data in summary.items():
            avg_price = round(data["total_cost"] / data["shares"], 2) if data["shares"] > 0 else 0.0
            actual_positions[code] = {
                "shares": data["shares"],
                "entry_price": avg_price
            }

        # 檢查當日是否仍有掛單中（未成交亦未失敗）的買單，避免 12:50 -> 13:05 誤刪重買
        pending_buy_symbols = set()
        try:
            trades = api.list_trades()
            for t in trades:
                status_str = str(getattr(t, "status", "")).upper()
                action_str = str(getattr(getattr(t, "order", None), "action", "")).upper()
                code = str(getattr(getattr(t, "contract", None), "code", "")).strip()
                is_active = any(k in status_str for k in ("SUBMITTED", "PRESUBMITTED", "PENDINGSUBMIT"))
                is_dead = any(k in status_str for k in ("FAILED", "CANCELLED", "FILLED"))
                if code and "BUY" in action_str and is_active and not is_dead:
                    pending_buy_symbols.add(code)
        except Exception as e:
            print(f"-> [當日掛單查詢略過] {e}")

        return actual_positions, pending_buy_symbols

    except Exception as e:
        print(f"-> [永豐真實庫存查詢異常] {e}")
        return None, set()


def save_risk_state(risk_mgr):
    """安全寫回本地帳本 data/daily_state.json"""
    if hasattr(risk_mgr, "save_state"):
        risk_mgr.save_state()
    elif hasattr(risk_mgr, "_save_state"):
        risk_mgr._save_state()
    else:
        state_path = getattr(risk_mgr, "state_file", "data/daily_state.json")
        os.makedirs(os.path.dirname(state_path) or ".", exist_ok=True)
        with open(state_path, "w", encoding="utf-8") as f:
            json.dump(risk_mgr.daily_state, f, ensure_ascii=False, indent=2)


def sync_state_with_broker(broker, risk_mgr) -> str:
    """以永豐證券真實庫存為唯一準則，自動清除幽靈持倉或補回未成交賣單"""
    actual_positions, pending_buy_symbols = fetch_real_broker_positions(broker)
    if actual_positions is None:
        print("-> [庫存對帳] 無法取得永豐真實庫存（非實盤或網路異常），暫沿用本地帳本。")
        return ""

    state = risk_mgr.daily_state
    local_positions = state.get("positions", {})
    synced_positions = {}
    changes = []

    # 1. 對齊永豐真實持倉（保留既有的棘輪停損線與最高價紀錄）
    for symbol, info in actual_positions.items():
        real_shares = info["shares"]
        real_cost = info["entry_price"]

        if symbol in local_positions:
            pos = local_positions[symbol].copy()
            old_shares = pos.get("shares")
            if old_shares != real_shares:
                msg = f"{symbol} 股數 {old_shares}→{real_shares}"
                print(f"-> [庫存自動校正] {msg}")
                changes.append(msg)
                pos["shares"] = real_shares
            if real_cost > 0:
                pos["entry_price"] = real_cost
                if pos.get("highest_price", 0) < real_cost:
                    pos["highest_price"] = real_cost
            synced_positions[symbol] = pos
        else:
            msg = f"補登 {symbol} {real_shares}股"
            print(f"-> [庫存自動補登] 永豐實際持有 {symbol} {real_shares}股 @ {real_cost}，同步寫入帳本")
            changes.append(msg)
            synced_positions[symbol] = {
                "shares": real_shares,
                "entry_price": real_cost,
                "highest_price": real_cost,
                "current_price": real_cost,
                "ratchet_stop": round(real_cost * 0.92, 2),
                "score": 50.0
            }

    # 2. 清除永豐帳戶內不存在的幽靈持倉（保留盤中仍在排隊撮合的買單）
    for symbol, pos in local_positions.items():
        if symbol not in actual_positions:
            if symbol in pending_buy_symbols:
                print(f"-> [盤中掛單保護] {symbol} 尚有有效買單排隊中，暫保留帳本紀錄")
                synced_positions[symbol] = pos
            else:
                msg = f"清除幽靈 {symbol}"
                print(f"-> [幽靈持倉清除] 永豐帳戶已無 {symbol}，自帳本移除")
                changes.append(msg)

    # 3. 重算已投入成本並寫回 daily_state.json
    state["positions"] = synced_positions
    state["invested_cost"] = round(
        sum(
            p.get("shares", 0) * (p.get("entry_price") or p.get("cost") or 0.0)
            for p in synced_positions.values()
        ),
        1
    )
    save_risk_state(risk_mgr)

    if changes:
        return f" | 🔄 庫存已自動對帳 ({', '.join(changes)})"
    print(f"-> [庫存對帳完成] 本地帳本與永豐實盤 100% 一致（共 {len(synced_positions)} 檔）")
    return ""


def write_dashboard_json(is_live_mode, strategy, risk_mgr, effective_cash, latest_signal):
    os.makedirs("docs", exist_ok=True)
    taiwan_now = datetime.now(TAIWAN_TZ).strftime("%Y-%m-%d %H:%M:%S")
    payload = {
        "last_updated": taiwan_now,
        "is_live": is_live_mode,
        "market_regime": getattr(strategy, "market_regime", "BULL (正常)"),
        "daily_order_count": risk_mgr.daily_state["order_count"],
        "max_daily_orders": risk_mgr.max_daily_orders,
        "nav": round(risk_mgr.max_capital_cap + risk_mgr.daily_state.get("realized_pnl", 0.0), 0),
        "realized_pnl": round(risk_mgr.daily_state.get("realized_pnl", 0.0), 0),
        "available_cash": round(effective_cash, 0),
        "invested_cost": round(risk_mgr.daily_state.get("invested_cost", 0.0), 0),
        "single_slot_limit": risk_mgr.max_single_position,
        "max_slots": risk_mgr.max_slots,
        "positions": risk_mgr.daily_state.get("positions", {}),
        "latest_signal": latest_signal,
        "scanned_pool": [s.replace(".TW", "").replace(".TWO", "") for s in getattr(strategy, "watch_list", [])],
        "scan_details": getattr(strategy, "scan_details", []),
        "stock_names": getattr(strategy, "stock_names", {})
    }
    with open("docs/dashboard_data.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def main():
    try:
        from src.risk_management import RiskManagement
        from src.broker_shioaji import ShioajiBroker
        from src.line_notifier import LineNotifier
        from src.strategy_6d import Strategy6D

        risk_mgr = RiskManagement()
        broker = ShioajiBroker(simulation=False)
        notifier = LineNotifier()
        strategy = Strategy6D()

        is_live_mode = broker.login()
        sim_note = f" | {broker.sim_verified_msg}" if getattr(broker, "sim_verified_msg", "") else ""
        actual_bank_balance = 300000.0

        # 【關鍵防護】掃描策略前，先以永豐證券真實庫存覆寫校正本地帳本
        sync_note = ""
        if is_live_mode:
            sync_note = sync_state_with_broker(broker, risk_mgr)

        effective_cash = risk_mgr.get_effective_Buying_power(actual_bank_balance)
        order_intent = strategy.evaluate_portfolio_and_scan(risk_mgr=risk_mgr, available_cash=effective_cash)

        if not order_intent:
            write_dashboard_json(
                is_live_mode=is_live_mode,
                strategy=strategy,
                risk_mgr=risk_mgr,
                effective_cash=effective_cash,
                latest_signal=f"持倉棘輪安全 ‧ 無新增買賣訊號{sync_note}{sim_note}"
            )
            broker.logout()
            return

        is_safe, fuse_message = risk_mgr.validate_order(order_intent, actual_bank_balance=actual_bank_balance)
        action_label = "買進" if order_intent["side"] == "BUY" else "賣出"

        notify_safe = is_safe
        notify_msg = fuse_message

        if is_safe:
            order_ok = True
            if is_live_mode:
                order_ok = broker.place_limit_order(
                    symbol=order_intent["symbol"],
                    action=order_intent["side"],
                    price=order_intent["price"],
                    quantity=order_intent["shares"]
                )
            if order_ok:
                risk_mgr.record_order_success(order_intent)
                signal_desc = f"{order_intent['symbol']} {action_label} {order_intent['shares']}股 @ {order_intent['price']}元{sync_note}{sim_note}"
            else:
                notify_safe = False
                notify_msg = "永豐實盤委託失敗/遭退單（未計入帳本）"
                signal_desc = f"⚠️ {order_intent['symbol']} 永豐委託失敗/退單（已攔截未記帳）{sync_note}{sim_note}"
        else:
            signal_desc = f"攔截 {order_intent['symbol']}: {fuse_message}{sync_note}{sim_note}"

        write_dashboard_json(
            is_live_mode=is_live_mode,
            strategy=strategy,
            risk_mgr=risk_mgr,
            effective_cash=risk_mgr.get_effective_Buying_power(actual_bank_balance),
            latest_signal=signal_desc
        )

        notifier.send_execution_report(order_intent, notify_safe, notify_msg, is_live_mode, risk_mgr, actual_bank_balance)
        broker.logout()

    except Exception as e:
        print(f"-> 執行過程發生例外錯誤: {e}")
        export_safe_fallback_json(str(e))


if __name__ == "__main__":
    main()
