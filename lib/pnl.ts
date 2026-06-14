import type {
  ClosedPosition,
  EngineStatusRow,
  FillRow,
  OpenPosition,
  PositionRow,
} from "./types";

interface PositionCycle {
  quantity: number;
  averagePrice: number;
  openedAt: string;
  entryQuantity: number;
  exitQuantity: number;
  exitNotional: number;
  realizedPnl: number;
}

export function buildClosedPositions(fills: FillRow[]): ClosedPosition[] {
  const grouped = new Map<string, FillRow[]>();
  for (const fill of fills) {
    const key = `${fill.deployment_id}:${fill.broker}:${fill.symbol}`;
    grouped.set(key, [...(grouped.get(key) ?? []), fill]);
  }

  const closed: ClosedPosition[] = [];
  for (const [groupKey, rows] of grouped) {
    rows.sort(
      (left, right) =>
        new Date(left.filled_at).getTime() - new Date(right.filled_at).getTime(),
    );
    let cycle: PositionCycle | null = null;

    for (const fill of rows) {
      let remaining =
        fill.side === "buy" ? Number(fill.quantity) : -Number(fill.quantity);
      const price = Number(fill.price);

      while (Math.abs(remaining) > 1e-9) {
        if (!cycle || Math.abs(cycle.quantity) <= 1e-9) {
          cycle = {
            quantity: remaining,
            averagePrice: price,
            openedAt: fill.filled_at,
            entryQuantity: Math.abs(remaining),
            exitQuantity: 0,
            exitNotional: 0,
            realizedPnl: 0,
          };
          remaining = 0;
          continue;
        }

        if (Math.sign(cycle.quantity) === Math.sign(remaining)) {
          const total = Math.abs(cycle.quantity) + Math.abs(remaining);
          cycle.averagePrice =
            (Math.abs(cycle.quantity) * cycle.averagePrice +
              Math.abs(remaining) * price) /
            total;
          cycle.quantity += remaining;
          cycle.entryQuantity += Math.abs(remaining);
          remaining = 0;
          continue;
        }

        const closeQuantity = Math.min(
          Math.abs(cycle.quantity),
          Math.abs(remaining),
        );
        const direction = Math.sign(cycle.quantity);
        cycle.realizedPnl +=
          closeQuantity * (price - cycle.averagePrice) * direction;
        cycle.exitQuantity += closeQuantity;
        cycle.exitNotional += closeQuantity * price;
        cycle.quantity += closeQuantity * Math.sign(remaining);
        remaining += closeQuantity * direction;

        if (Math.abs(cycle.quantity) <= 1e-9) {
          closed.push({
            key: `${groupKey}:${cycle.openedAt}:${fill.filled_at}`,
            broker: fill.broker,
            symbol: fill.symbol,
            direction: direction > 0 ? "long" : "short",
            quantity: cycle.exitQuantity,
            averageEntryPrice: cycle.averagePrice,
            averageExitPrice: cycle.exitNotional / cycle.exitQuantity,
            realizedPnl: cycle.realizedPnl,
            openedAt: cycle.openedAt,
            closedAt: fill.filled_at,
          });
          cycle = null;
        }
      }
    }
  }
  return closed.sort(
    (left, right) =>
      new Date(right.closedAt).getTime() - new Date(left.closedAt).getTime(),
  );
}

export function enrichOpenPositions(
  positions: PositionRow[],
  engines: EngineStatusRow[],
): OpenPosition[] {
  return positions
    .filter((position) => position.status === "open")
    .map((position) => {
      const engine = engines.find(
        (item) =>
          item.deployment_id === position.deployment_id &&
          item.broker === position.broker &&
          item.symbol === position.symbol,
      );
      const lastPrice =
        engine?.last_price === null || engine?.last_price === undefined
          ? null
          : Number(engine.last_price);
      const averagePrice =
        position.average_price === null ? null : Number(position.average_price);
      const quantity = Number(position.quantity);
      return {
        ...position,
        quantity,
        average_price: averagePrice,
        lastPrice,
        unrealizedPnl:
          lastPrice === null || averagePrice === null
            ? null
            : (lastPrice - averagePrice) * quantity,
      };
    });
}
