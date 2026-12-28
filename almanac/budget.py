"""Keeps the cost of the AI, which only sorts the stories, under a daily cap."""
import sqlite3

from .settings import AIConfig


class SpendingCapReached(Exception):
    pass


class Budget:
    """Counts every call against today's cap, including retries and unusable answers."""

    def __init__(self, conn: sqlite3.Connection, config: AIConfig, day: str,
                 prices: tuple[float, float] | None = None):
        """prices: input and output, for a model other than the one in .env. The cap covers both together."""
        self.conn, self.config, self.day, self.prices = conn, config, day, prices

    def _cost(self, input_tokens: int, output_tokens: int) -> float:
        c = self.config
        new = c.new_prices_from and self.day >= c.new_prices_from.isoformat()
        input_price = c.new_input_usd_per_million if new else c.input_usd_per_million
        output_price = c.new_output_usd_per_million if new else c.output_usd_per_million
        if self.prices:
            input_price, output_price = self.prices
        return (input_tokens * input_price + output_tokens * output_price) / 1_000_000

    def spent(self) -> float:
        row = self.conn.execute("SELECT cost_usd FROM llm_usage WHERE date = ?", (self.day,)).fetchone()
        return row["cost_usd"] if row else 0.0

    def require_room(self, prompt: str, max_output_tokens: int) -> None:
        """Checked before a call, using the most it could cost, so the cap is never passed."""
        worst = self._cost(len(prompt) // 2, max_output_tokens)
        if self.spent() + worst > self.config.daily_cap_usd:
            raise SpendingCapReached

    def record(self, input_tokens: int, output_tokens: int) -> None:
        self.conn.execute(
            """INSERT INTO llm_usage (date, input_tokens, output_tokens, cost_usd) VALUES (?, ?, ?, ?)
               ON CONFLICT (date) DO UPDATE SET input_tokens = input_tokens + excluded.input_tokens,
                   output_tokens = output_tokens + excluded.output_tokens, cost_usd = cost_usd + excluded.cost_usd""",
            (self.day, input_tokens, output_tokens, self._cost(input_tokens, output_tokens)))
