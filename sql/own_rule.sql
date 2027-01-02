-- One rule the owner sets himself for two weeks, and his answer for each practice trade begun in that time: kept, not kept, or null when it did not apply. Same owner rule as equity_operations.practice_trades.
-- A rule's words and its beginning are never changed: it can only be ended once. An answer can be put right.
BEGIN;
CREATE TABLE equity_operations.own_rules (
    rule_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id text NOT NULL CHECK (owner_id ~ '^[0-9a-f]{64}$'),
    words text NOT NULL CHECK (length(words) BETWEEN 5 AND 200),
    begun_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    ended_at timestamptz CHECK (ended_at >= begun_at)
);
CREATE INDEX own_rules_owner ON equity_operations.own_rules (owner_id, begun_at DESC);
CREATE TABLE equity_operations.own_rule_answers (
    owner_id text NOT NULL CHECK (owner_id ~ '^[0-9a-f]{64}$'),
    rule_id uuid NOT NULL REFERENCES equity_operations.own_rules,
    trade_id uuid NOT NULL REFERENCES equity_operations.practice_trades,
    kept boolean,
    answered_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (rule_id, trade_id)
);
CREATE INDEX own_rule_answers_owner ON equity_operations.own_rule_answers (owner_id);
CREATE INDEX own_rule_answers_trade ON equity_operations.own_rule_answers (trade_id);
ALTER TABLE equity_operations.own_rules ENABLE ROW LEVEL SECURITY;
ALTER TABLE equity_operations.own_rules FORCE ROW LEVEL SECURITY;
ALTER TABLE equity_operations.own_rule_answers ENABLE ROW LEVEL SECURITY;
ALTER TABLE equity_operations.own_rule_answers FORCE ROW LEVEL SECURITY;
REVOKE ALL ON equity_operations.own_rules,equity_operations.own_rule_answers FROM PUBLIC,anon,authenticated,service_role,equity_research_collector,quant_app_runtime;
GRANT SELECT,INSERT ON equity_operations.own_rules,equity_operations.own_rule_answers TO quant_app_runtime;
GRANT UPDATE (ended_at) ON equity_operations.own_rules TO quant_app_runtime;
GRANT UPDATE (kept,answered_at) ON equity_operations.own_rule_answers TO quant_app_runtime;
CREATE POLICY own_rules_owner_read ON equity_operations.own_rules FOR SELECT TO quant_app_runtime
    USING (owner_id = current_setting('app.position_owner',true));
CREATE POLICY own_rules_owner_add ON equity_operations.own_rules FOR INSERT TO quant_app_runtime
    WITH CHECK (owner_id = current_setting('app.position_owner',true) AND ended_at IS NULL);
CREATE POLICY own_rules_owner_end ON equity_operations.own_rules FOR UPDATE TO quant_app_runtime
    USING (owner_id = current_setting('app.position_owner',true) AND ended_at IS NULL)
    WITH CHECK (owner_id = current_setting('app.position_owner',true) AND ended_at IS NOT NULL);
CREATE POLICY own_rule_answers_owner_read ON equity_operations.own_rule_answers FOR SELECT TO quant_app_runtime
    USING (owner_id = current_setting('app.position_owner',true));
CREATE POLICY own_rule_answers_owner_add ON equity_operations.own_rule_answers FOR INSERT TO quant_app_runtime
    WITH CHECK (owner_id = current_setting('app.position_owner',true) AND EXISTS (SELECT 1 FROM equity_operations.own_rules r WHERE r.rule_id = own_rule_answers.rule_id) AND EXISTS (SELECT 1 FROM equity_operations.practice_trades t WHERE t.trade_id = own_rule_answers.trade_id));
CREATE POLICY own_rule_answers_owner_change ON equity_operations.own_rule_answers FOR UPDATE TO quant_app_runtime
    USING (owner_id = current_setting('app.position_owner',true))
    WITH CHECK (owner_id = current_setting('app.position_owner',true));
COMMIT;
