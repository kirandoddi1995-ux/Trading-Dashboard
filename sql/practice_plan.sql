-- The plan of a practice trade, written when it begins: where the owner means to leave with a loss and with a gain. Optional, and like the rest of a trade never changed afterwards (the runtime may only update leave and left_at).
BEGIN;
ALTER TABLE equity_operations.practice_trades
    ADD COLUMN stop numeric(14,4) CHECK (stop > 0),
    ADD COLUMN target numeric(14,4) CHECK (target > 0),
    ADD CONSTRAINT practice_trades_plan_sides CHECK ((stop IS NULL OR (stop < entry) = bought_first AND stop <> entry) AND (target IS NULL OR (target > entry) = bought_first AND target <> entry));
COMMIT;
