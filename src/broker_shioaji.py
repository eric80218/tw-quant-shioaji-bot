import os
import time
import base64


class ShioajiBroker:
    def __init__(self, simulation=False):
        self.simulation = simulation
        self.api = None
        self.is_logged_in = False
        self.sim_verified_msg = ""

    def _prepare_ca_file(self, ca_base64: str) -> str:
        """將 GitHub Secrets 中的 Base64 字串還原為 /tmp/Sinopac.pfx 實體憑證檔"""
        ca_path = "/tmp/Sinopac.pfx"
        clean_b64 = ca_base64.strip().replace("\n", "").replace("\r", "").replace(" ", "")
        with open(ca_path, "wb") as f:
            f.write(base64.b64decode(clean_b64))
        return ca_path

    def login(self) -> bool:
        api_key = os.environ.get("SHIOAJI_API_KEY", "").strip()
        secret_key = os.environ.get("SHIOAJI_SECRET_KEY", "").strip()
        ca_base64 = os.environ.get("SHIOAJI_CA_BASE64", "").strip()
        ca_passwd = os.environ.get("CA_PASSWORD", "").strip()

        if not api_key or not secret_key or self.simulation or not ca_base64 or not ca_passwd:
            print("-> 【Paper Trading 沙盒模式】金鑰或憑證未齊全，以模擬沙盒運行。")
            return False

        try:
            import shioaji as sj
            self.api = sj.Shioaji(simulation=False)
            self.api.login(api_key=api_key, secret_key=secret_key)

            # 等待商品合約檔載入完成（最多 15 秒），避免下單時查無合約
            for _ in range(15):
                try:
                    if self.api.Contracts.Stocks["2330"] is not None:
                        break
                except Exception:
                    pass
                time.sleep(1)

            ca_path = self._prepare_ca_file(ca_base64)
            self.api.activate_ca(ca_path=ca_path, ca_passwd=ca_passwd)

            self.is_logged_in = True
            self.sim_verified_msg = "🟢 永豐實盤與憑證已連線"
            print("-> 【Shioaji 實盤模式】永豐金 API 登入與 .pfx 憑證載入成功！")
            return True
        except Exception as e:
            print(f"-> 【實盤連線異常】({e})")
            self.sim_verified_msg = f"⚠️ 實盤連線異常: {e}"
            self.is_logged_in = False
            return False

    def get_actual_positions(self):
        """查詢永豐零股真實庫存（強制使用 Unit.Share 並加總同標的均價）"""
        if not self.is_logged_in or not self.api:
            return None
        try:
            import shioaji as sj
            try:
                positions = self.api.list_positions(
                    self.api.stock_account, unit=sj.constant.Unit.Share
                )
            except TypeError:
                positions = self.api.list_positions(self.api.stock_account)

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

            return {
                code: {
                    "shares": data["shares"],
                    "entry_price": round(data["total_cost"] / data["shares"], 2)
                }
                for code, data in summary.items()
            }
        except Exception as e:
            print(f"-> [永豐庫存查詢異常] {e}")
            return None

    def place_limit_order(self, symbol: str, action: str, price: float, quantity: int) -> bool:
        if not self.is_logged_in or not self.api:
            print(f"-> [模擬下單] {action} {symbol} {quantity}股 @ {price}元")
            return True
        try:
            import shioaji as sj
            contract = self.api.Contracts.Stocks[symbol]
            if not contract:
                print(f"-> [實盤委託失敗] 找不到 {symbol} 合約")
                return False

            lot_enum = getattr(sj.constant, "StockOrderLot", getattr(sj.constant, "TFTStockOrderLot", None))
            intraday_odd = getattr(lot_enum, "IntradayOdd", "IntradayOdd")

            order = self.api.Order(
                price=price,
                quantity=quantity,
                action=sj.constant.Action.Buy if action == "BUY" else sj.constant.Action.Sell,
                price_type=sj.constant.StockPriceType.LMT,
                order_type=sj.constant.OrderType.ROD,
                order_lot=intraday_odd,
                account=self.api.stock_account
            )
            trade = self.api.place_order(contract, order)

            # 等待 2 秒並向永豐主機主動刷新委託狀態，抓出非同步退單
            time.sleep(2)
            self.api.update_status(self.api.stock_account)

            # 從最新委託清單重新比對同一筆 order id，確保拿到最終狀態
            order_id = getattr(getattr(trade, "order", None), "id", None)
            latest_trade = trade
            if order_id:
                for t in self.api.list_trades():
                    if getattr(getattr(t, "order", None), "id", None) == order_id:
                        latest_trade = t
                        break

            status_obj = getattr(latest_trade, "status", None)
            status_str = str(getattr(status_obj, "status", status_obj)).upper()
            status_msg = getattr(status_obj, "msg", "")
            print(f"-> [實盤委託最終回報] 狀態: {status_str} | 訊息: {status_msg} | Trade: {latest_trade}")

            if any(k in status_str for k in ("FAILED", "CANCELLED", "INACTIVE")):
                print(f"-> [實盤退單攔截] 委託未成功 ({status_str}): {status_msg}")
                return False
            return True
        except Exception as e:
            print(f"-> [實盤委託失敗] {e}")
            return False

    def logout(self):
        if self.is_logged_in and self.api:
            try:
                self.api.logout()
            except Exception:
                pass
