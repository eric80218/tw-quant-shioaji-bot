import math
import requests
import yfinance as yf
import pandas as pd
import numpy as np
from datetime import datetime, timedelta, timezone

TAIWAN_TZ = timezone(timedelta(hours=8))


class Strategy6D:
    def __init__(self, watch_list=None):
        self.fallback_list = [
            "2330.TW", "2454.TW", "2317.TW", "2382.TW", "3231.TW",
            "2357.TW", "2308.TW", "3711.TW", "2379.TW", "3034.TW",
            "1519.TW", "1513.TW", "2603.TW", "2609.TW", "2368.TW",
            "1232.TW", "1216.TW", "2881.TW", "2882.TW", "2891.TW"
        ]
        self.stock_names = {
            "1802": "台玻", "2355": "敬鵬", "2330": "台積電", "2454": "聯發科", "2317": "鴻海",
            "2382": "廣達", "3231": "緯創", "2357": "華碩", "2308": "台達電", "3711": "日月光投控",
            "2379": "瑞昱", "3034": "聯詠", "1519": "華城", "1513": "中興電", "2603": "長榮",
            "2609": "陽明", "2368": "金像電", "1232": "大統益", "1216": "統一", "2881": "富邦金",
            "2882": "國泰金", "2891": "中信金", "2884": "玉山金", "5880": "合庫金", "2883": "凱基金",
            "2885": "元大金", "2303": "聯電", "2615": "萬海", "2618": "長榮航", "2610": "華航",
            "3045": "台灣大", "4904": "遠傳", "2313": "華通", "3037": "欣興", "2344": "華邦電",
            "2408": "南亞科", "2412": "中華電"
        }
        self.max_single_amount = 15000.0
        self.min_single_amount = 3510.0
        self.atr_multiplier = 2.0
        self.max_stop_loss_pct = 0.08          # 單筆初始硬停損上限 (-8%)
        self.market_crash_pct = -1.5           # 0050 單日重挫熔斷門檻 (-1.5%)
        self.rotation_threshold = 7.5
        self.market_regime = "BULL (大盤多頭 ‧ 開放 3 倉)"
        self.scan_details = []
        self.watch_list = watch_list or self.fetch_dynamic_top20()

    @staticmethod
    def get_tick_size(price: float) -> float:
        if price < 10:
            return 0.01
        elif price < 50:
            return 0.05
        elif price < 100:
            return 0.1
        elif price < 500:
            return 0.5
        elif price < 1000:
            return 1.0
        else:
            return 5.0

    def align_tw_tick(self, raw_price: float, side: str = "NONE", aggressive_ticks: int = 1) -> float:
        tick = self.get_tick_size(raw_price)
        if side == "BUY":
            adjusted = raw_price + (tick * aggressive_ticks)
            steps = math.floor(round(adjusted / tick, 6))
        elif side == "SELL":
            adjusted = max(tick, raw_price - (tick * aggressive_ticks))
            steps = math.ceil(round(adjusted / tick, 6))
        else:
            steps = round(raw_price / tick)
        return round(steps * tick, 2)

    def check_market_regime(self) -> int:
        try:
            df = yf.Ticker("0050.TW").history(period="3mo")
            if df.empty or len(df) < 22:
                return 3
            df["MA20"] = df["Close"].rolling(window=20).mean()
            close_p = float(df.iloc[-1]["Close"])
            prev_close = float(df.iloc[-2]["Close"])
            ma20 = float(df.iloc[-1]["MA20"])
            daily_chg_pct = ((close_p - prev_close) / prev_close) * 100.0 if prev_close > 0 else 0.0

            if close_p < ma20:
                self.market_regime = f"DEFENSIVE (0050跌破月線 {close_p:.1f}<{ma20:.1f} ‧ 空手 0 倉)"
                return 0
            if daily_chg_pct <= self.market_crash_pct:
                self.market_regime = f"DEFENSIVE (0050單日重挫 {daily_chg_pct:.2f}% ‧ 暫停開倉 0 倉)"
                return 0

            self.market_regime = f"BULL (0050站穩月線 {close_p:.1f}>={ma20:.1f} ‧ 開放 3 倉)"
            return 3
        except Exception as e:
            print(f"-> [大盤濾網異常] {e}")
            return 3

    def fetch_dynamic_top20(self) -> list:
        print("-> 【動態選股池】正在連線台灣證交所 (TWSE) 抓取最新全市場熱門 20 強與即時中文股名...")
        url = "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL"
        try:
            res = requests.get(url, timeout=10)
            if res.status_code == 200:
                data = res.json()
                candidates = []
                for row in data:
                    code = str(row.get("Code", "")).strip()
                    name = str(row.get("Name", "")).strip()
                    if len(code) != 4 or not code.isdigit() or code.startswith("00"):
                        continue
                    if name:
                        self.stock_names[code] = name
                    try:
                        close_p = float(str(row.get("ClosingPrice", "0")).replace(",", ""))
                        trade_val = float(str(row.get("TradeValue", "0")).replace(",", ""))
                    except ValueError:
                        continue

                    if 20.0 <= close_p <= 1500.0 and trade_val > 0:
                        candidates.append((code, trade_val))

                candidates.sort(key=lambda x: x[1], reverse=True)
                top20 = [f"{c[0]}.TW" for c in candidates[:20]]
                if len(top20) >= 10:
                    return top20
        except Exception as e:
            print(f"-> 動態抓取異常 ({e})，自動啟用內建 20 強與備援股名字典。")

        return self.fallback_list

    def calculate_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        df['MA5'] = df['Close'].rolling(window=5).mean()
        df['MA20'] = df['Close'].rolling(window=20).mean()

        high_low = df['High'] - df['Low']
        high_close = np.abs(df['High'] - df['Close'].shift())
        low_close = np.abs(df['Low'] - df['Close'].shift())
        df['ATR_14'] = np.max(pd.concat([high_low, high_close, low_close], axis=1), axis=1).rolling(window=14).mean()

        delta = df['Close'].diff()
        gain = (delta.where(delta > 0, 0)).rolling(window=14).mean()
        loss = (-delta.where(delta < 0, 0)).rolling(window=14).mean()
        df['RSI_14'] = 100 - (100 / (1 + (gain / loss)))
        return df

    def evaluate_portfolio_and_scan(self, risk_mgr, available_cash: float) -> dict:
        allowed_slots = self.check_market_regime()
        risk_mgr.max_slots = allowed_slots

        positions = risk_mgr.daily_state.get("positions", {})
        now_tw = datetime.now(TAIWAN_TZ)
        today_str = now_tw.strftime("%Y%m%d")
        weekday = now_tw.weekday()  # 0=週一 ... 4=週五, 5=週六, 6=週日
        current_hm = now_tw.hour * 100 + now_tw.minute
        self.scan_details = []

        weakest_symbol = None
        weakest_score = 999.0
        atr_sell_order = None

        for sym, pos in list(positions.items()):
            try:
                df = yf.Ticker(f"{sym}.TW").history(period="3mo")
                if df.empty or len(df) < 20:
                    continue
                df = self.calculate_indicators(df)
                latest = df.iloc[-1]
                if pd.isna(latest['ATR_14']) or pd.isna(latest['RSI_14']) or pd.isna(latest['MA5']):
                    continue

                close_p = float(latest['Close'])
                atr = float(latest['ATR_14'])
                rsi = float(latest['RSI_14'])
                ma5 = float(latest['MA5'])

                entry_p = float(pos["entry_price"])
                highest_p = max(float(pos.get("highest_price", close_p)), close_p)

                # 取 14D ATR 移動停損與 -8% 硬停損上限兩者較嚴格者
                atr_stop = self.align_tw_tick(highest_p - (self.atr_multiplier * atr), side="NONE")
                hard_stop = self.align_tw_tick(entry_p * (1.0 - self.max_stop_loss_pct), side="NONE")
                raw_stop = max(atr_stop, hard_stop)

                if highest_p >= entry_p + (1.5 * atr):
                    raw_stop = max(raw_stop, self.align_tw_tick(entry_p * 1.005, side="NONE"))

                new_ratchet_stop = max(float(pos.get("ratchet_stop", 0.0)), raw_stop)
                current_score = round(rsi + ((close_p - ma5) / ma5 * 100), 2)

                pos["highest_price"] = self.align_tw_tick(highest_p, side="NONE")
                pos["current_price"] = self.align_tw_tick(close_p, side="NONE")
                pos["ratchet_stop"] = new_ratchet_stop
                pos["score"] = current_score

                if current_score < weakest_score:
                    weakest_score = current_score
                    weakest_symbol = sym

                if close_p <= new_ratchet_stop and atr_sell_order is None:
                    # 停損賣單讓價 3 檔確保零股順利撮合出清
                    sell_limit_price = self.align_tw_tick(close_p, side="SELL", aggressive_ticks=3)
                    stop_label = "-8% 硬停損上限" if new_ratchet_stop <= hard_stop else "14D ATR 棘輪線"
                    atr_sell_order = {
                        "hash_id": f"{today_str}_TW_{sym}_SELL_ATR",
                        "symbol": sym,
                        "side": "SELL",
                        "order_type": "LIMIT",
                        "price": sell_limit_price,
                        "shares": int(pos["shares"]),
                        "strategy_score": current_score,
                        "atr": round(atr, 2),
                        "ratchet_stop": new_ratchet_stop,
                        "reason": f"盤中防崩盤：跌破 {stop_label} ({new_ratchet_stop}元)"
                    }
            except Exception as e:
                print(f"-> 巡檢持倉 {sym} 發生異常: {e}")

        risk_mgr.save_state()

        best_candidate = None
        highest_score = -999.0

        for symbol_raw in self.watch_list:
            pure_sym = symbol_raw.replace(".TW", "").replace(".TWO", "")
            stock_name = self.stock_names.get(pure_sym, pure_sym)

            if pure_sym in positions:
                p_info = positions[pure_sym]
                self.scan_details.append({
                    "symbol": pure_sym,
                    "name": stock_name,
                    "price": p_info.get("current_price", p_info.get("entry_price", 0)),
                    "score": p_info.get("score", 0),
                    "status": "HOLDING"
                })
                continue

            try:
                df = yf.Ticker(symbol_raw).history(period="3mo")
                if df.empty or len(df) < 25:
                    continue
                df = self.calculate_indicators(df)
                latest, prev = df.iloc[-1], df.iloc[-2]
                if pd.isna(latest['ATR_14']) or pd.isna(latest['RSI_14']) or pd.isna(prev['RSI_14']) or pd.isna(latest['MA20']):
                    continue

                close_p = float(latest['Close'])
                ma5 = float(latest['MA5'])
                ma20 = float(latest['MA20'])
                rsi_today = float(latest['RSI_14'])
                rsi_yest = float(prev['RSI_14'])
                atr = float(latest['ATR_14'])

                score = round(rsi_today + ((close_p - ma5) / ma5 * 100), 1)
                is_pass = (close_p > ma5) and (close_p > ma20) and (rsi_today > rsi_yest)

                self.scan_details.append({
                    "symbol": pure_sym,
                    "name": stock_name,
                    "price": round(close_p, 1),
                    "score": score,
                    "status": "PASS" if is_pass else "WAIT"
                })

                if is_pass and score > highest_score:
                    highest_score = score
                    buy_limit_price = self.align_tw_tick(close_p, side="BUY", aggressive_ticks=1)
                    atr_stop = self.align_tw_tick(close_p - (self.atr_multiplier * atr), side="NONE")
                    hard_stop = self.align_tw_tick(close_p * (1.0 - self.max_stop_loss_pct), side="NONE")
                    init_stop = max(atr_stop, hard_stop)
                    best_candidate = {
                        "symbol": pure_sym,
                        "price": buy_limit_price,
                        "atr": round(atr, 2),
                        "score": score,
                        "ratchet_stop": init_stop
                    }
            except Exception:
                continue

        self.scan_details.sort(key=lambda x: x.get("score", 0), reverse=True)

        # 嚴格交易時段鎖：週末 (weekday >= 5) 或盤後/盤前 (不在 09:00~13:25 之間) 僅更新雷達，絕不發送買賣委託
        if weekday >= 5 or not (900 <= current_hm <= 1325):
            print("-> [非交易時段保護] 目前為休市時間，僅更新 20 強戰情雷達，不發送買賣單。")
            return None

        # 盤中 09:00 ~ 13:25 若觸發停損，優先執行停損賣出（不受空頭 0 倉限制）
        if atr_sell_order:
            return atr_sell_order

        # 盤中防追高鎖：09:00 ~ 12:44 僅巡檢停損，12:45 ~ 13:25 尾盤確認時段才開放買進與換股
        if current_hm < 1245:
            return None

        # 空頭 0 倉防護：大盤處於防禦狀態時只賣不買，禁止新開倉與換股輪動
        if allowed_slots <= 0:
            print(f"-> [空頭 0 倉防護] {self.market_regime}，禁止買進與換股。")
            return None

        if not best_candidate:
            return None

        # 已達開放倉數上限：僅評估換股輪動，絕不超買
        if len(positions) >= allowed_slots:
            if weakest_symbol:
                score_diff = round(best_candidate["score"] - weakest_score, 2)
                if score_diff >= self.rotation_threshold:
                    weak_pos = positions[weakest_symbol]
                    raw_sell_p = float(weak_pos.get("current_price", weak_pos["entry_price"]))
                    sell_limit_price = self.align_tw_tick(raw_sell_p, side="SELL", aggressive_ticks=2)
                    return {
                        "hash_id": f"{today_str}_TW_{weakest_symbol}_SELL_ROTATE",
                        "symbol": weakest_symbol,
                        "side": "SELL",
                        "order_type": "LIMIT",
                        "price": sell_limit_price,
                        "shares": int(weak_pos["shares"]),
                        "strategy_score": weakest_score,
                        "atr": best_candidate["atr"],
                        "ratchet_stop": weak_pos["ratchet_stop"],
                        "reason": f"換股輪動：{best_candidate['symbol']} 領先 +{score_diff} 分"
                    }
            return None

        target_amount = min(self.max_single_amount, available_cash * 0.95)
        if target_amount < self.min_single_amount:
            return None

        shares = int(target_amount // best_candidate["price"])
        if shares < 1:
            return None

        return {
            "hash_id": f"{today_str}_TW_{best_candidate['symbol']}_BUY_6D",
            "symbol": best_candidate["symbol"],
            "side": "BUY",
            "order_type": "LIMIT",
            "price": best_candidate["price"],
            "shares": shares,
            "strategy_score": best_candidate["score"],
            "atr": best_candidate["atr"],
            "ratchet_stop": best_candidate["ratchet_stop"],
            "reason": f"尾盤確認突破+Tick對齊 (棘輪/-8%硬停損 {best_candidate['ratchet_stop']}元)"
        }
