from datetime import datetime, timezone

from .jd import JDProvider, JDProviderError, extract_sku, yuan_to_cents


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def row_dict(row):
    item = dict(row)
    item["enabled"] = bool(item.get("enabled", 0))
    return item


class MonitorService:
    def __init__(self, db, provider=None):
        self.db = db
        self.provider = provider or JDProvider()

    def list_products(self):
        with self.db.connect() as conn:
            rows = conn.execute(
                """SELECT p.*,
                (SELECT COUNT(*) FROM alerts a WHERE a.product_id=p.id AND a.is_read=0) unread_alerts
                FROM products p ORDER BY p.created_at DESC, p.id DESC"""
            ).fetchall()
        return [row_dict(row) for row in rows]

    def get_product(self, product_id):
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
        if not row:
            raise LookupError("商品不存在")
        return row_dict(row)

    def add_product(self, value, target_price):
        sku = extract_sku(value)
        target_cents = yuan_to_cents(target_price)
        canonical_url = f"https://item.jd.com/{sku}.html"
        snapshot = None
        error = None
        try:
            snapshot = self.provider.fetch(sku)
        except JDProviderError as exc:
            error = str(exc)
        name = snapshot.name if snapshot else f"京东商品 {sku}"
        with self.db.connect() as conn:
            try:
                cursor = conn.execute(
                    """INSERT INTO products
                    (sku,url,name,image_url,target_price_cents,current_price_cents,last_checked_at,last_error)
                    VALUES (?,?,?,?,?,?,?,?)""",
                    (
                        sku, canonical_url, name, snapshot.image_url if snapshot else None,
                        target_cents, snapshot.price_cents if snapshot else None,
                        now_iso(), error,
                    ),
                )
            except Exception as exc:
                if "UNIQUE constraint" in str(exc):
                    raise ValueError("该商品已在监控列表中") from exc
                raise
            product_id = cursor.lastrowid
            if snapshot:
                self._record_snapshot(conn, product_id, snapshot.price_cents, target_cents, name)
        return self.get_product(product_id)

    def _record_snapshot(self, conn, product_id, price_cents, target_cents, name):
        conn.execute(
            "INSERT INTO price_history(product_id,price_cents,checked_at) VALUES (?,?,?)",
            (product_id, price_cents, now_iso()),
        )
        previous = conn.execute(
            "SELECT price_cents FROM price_history WHERE product_id=? ORDER BY id DESC LIMIT 1 OFFSET 1",
            (product_id,),
        ).fetchone()
        crossed = price_cents <= target_cents and (not previous or previous[0] > target_cents)
        if crossed:
            message = f"{name} 已降至 ¥{price_cents / 100:.2f}，达到目标价"
            conn.execute(
                """INSERT INTO alerts(product_id,price_cents,target_price_cents,message)
                VALUES (?,?,?,?)""",
                (product_id, price_cents, target_cents, message),
            )

    def check_product(self, product_id):
        product = self.get_product(product_id)
        try:
            snapshot = self.provider.fetch(product["sku"])
        except JDProviderError as exc:
            with self.db.connect() as conn:
                conn.execute(
                    "UPDATE products SET last_checked_at=?,last_error=? WHERE id=?",
                    (now_iso(), str(exc), product_id),
                )
            raise
        with self.db.connect() as conn:
            conn.execute(
                """UPDATE products SET name=?,image_url=COALESCE(?,image_url),current_price_cents=?,
                last_checked_at=?,last_error=NULL WHERE id=?""",
                (snapshot.name, snapshot.image_url, snapshot.price_cents, now_iso(), product_id),
            )
            self._record_snapshot(
                conn, product_id, snapshot.price_cents, product["target_price_cents"], snapshot.name
            )
        return self.get_product(product_id)

    def check_all(self):
        products = [p for p in self.list_products() if p["enabled"]]
        results = {"checked": 0, "failed": 0}
        for product in products:
            try:
                self.check_product(product["id"])
                results["checked"] += 1
            except JDProviderError:
                results["failed"] += 1
        return results

    def update_product(self, product_id, payload):
        self.get_product(product_id)
        updates, values = [], []
        if "target_price" in payload:
            updates.append("target_price_cents=?")
            values.append(yuan_to_cents(payload["target_price"]))
        if "enabled" in payload:
            updates.append("enabled=?")
            values.append(1 if bool(payload["enabled"]) else 0)
        if not updates:
            raise ValueError("没有可更新的字段")
        values.append(product_id)
        with self.db.connect() as conn:
            conn.execute(f"UPDATE products SET {','.join(updates)} WHERE id=?", values)
        return self.get_product(product_id)

    def delete_product(self, product_id):
        with self.db.connect() as conn:
            result = conn.execute("DELETE FROM products WHERE id=?", (product_id,))
        if result.rowcount == 0:
            raise LookupError("商品不存在")

    def history(self, product_id, limit=100):
        self.get_product(product_id)
        limit = max(1, min(int(limit), 500))
        with self.db.connect() as conn:
            rows = conn.execute(
                """SELECT price_cents,checked_at FROM price_history
                WHERE product_id=? ORDER BY checked_at DESC,id DESC LIMIT ?""",
                (product_id, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def alerts(self):
        with self.db.connect() as conn:
            rows = conn.execute(
                """SELECT a.*,p.name,p.url FROM alerts a JOIN products p ON p.id=a.product_id
                ORDER BY a.created_at DESC,a.id DESC LIMIT 100"""
            ).fetchall()
        return [row_dict(row) for row in rows]

    def mark_alert_read(self, alert_id):
        with self.db.connect() as conn:
            result = conn.execute("UPDATE alerts SET is_read=1 WHERE id=?", (alert_id,))
        if result.rowcount == 0:
            raise LookupError("提醒不存在")
