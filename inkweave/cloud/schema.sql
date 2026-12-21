-- InkWeave 合笔 · 云端数据表结构（WorkBuddy Cloud Service / PostgreSQL）
-- 单一来源：本文件与云端实际执行的迁移保持一致；应用代码不跑 DDL。
-- 约定：owner_id TEXT NOT NULL DEFAULT auth.uid()；RLS 一律 owner_id = auth.uid()；app 不发送 owner_id。

CREATE TABLE projects (
  id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  owner_id TEXT NOT NULL DEFAULT auth.uid(),
  owner_name TEXT,
  title TEXT NOT NULL,
  topic TEXT,
  brief JSONB NOT NULL DEFAULT '{}'::jsonb,
  status TEXT NOT NULL DEFAULT 'draft',
  cover_color TEXT DEFAULT 'indigo',
  words INTEGER NOT NULL DEFAULT 0,
  metrics JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- updated_at 由数据库自动维护（应用不手写该字段）
CREATE OR REPLACE FUNCTION public.inkweave_touch_updated_at() RETURNS trigger
LANGUAGE plpgsql AS $$ BEGIN NEW.updated_at = now(); RETURN NEW; END $$;
CREATE TRIGGER projects_touch_updated_at BEFORE UPDATE ON projects
  FOR EACH ROW EXECUTE FUNCTION public.inkweave_touch_updated_at();

CREATE TABLE sources (
  id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  project_id BIGINT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  owner_id TEXT NOT NULL DEFAULT auth.uid(),
  card_id TEXT,
  source_type TEXT NOT NULL DEFAULT 'web',
  title TEXT NOT NULL,
  creator TEXT,
  year TEXT,
  publisher TEXT,
  locator TEXT,
  url TEXT,
  quote TEXT,
  summary TEXT,
  credibility INTEGER DEFAULT 3,
  rights TEXT NOT NULL DEFAULT 'cite-only',
  privacy TEXT NOT NULL DEFAULT 'green',
  ai_ingest TEXT DEFAULT 'yes',
  work_id TEXT,
  tags_json JSONB DEFAULT '{}'::jsonb,
  license_json JSONB DEFAULT '{}'::jsonb,
  origin TEXT DEFAULT 'human-cloud',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX sources_project_card_uidx ON sources(project_id, card_id) WHERE card_id IS NOT NULL;

CREATE TABLE documents (
  id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  project_id BIGINT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  owner_id TEXT NOT NULL DEFAULT auth.uid(),
  kind TEXT NOT NULL DEFAULT 'final',
  title TEXT,
  content TEXT NOT NULL DEFAULT '',
  version INTEGER NOT NULL DEFAULT 1,
  words INTEGER NOT NULL DEFAULT 0,
  note TEXT,
  author TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE settings (
  id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  owner_id TEXT NOT NULL DEFAULT auth.uid(),
  owner_name TEXT,
  prefs JSONB NOT NULL DEFAULT '{}'::jsonb,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX settings_owner_uidx ON settings(owner_id);

CREATE TABLE timecapsules (
  id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  owner_id TEXT NOT NULL DEFAULT auth.uid(),
  project_id BIGINT,
  title TEXT NOT NULL,
  content TEXT NOT NULL DEFAULT '',
  kind TEXT NOT NULL DEFAULT 'note',
  unlock_at TIMESTAMPTZ,
  opened_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE chat_messages (
  id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  owner_id TEXT NOT NULL DEFAULT auth.uid(),
  project_id BIGINT,
  role TEXT NOT NULL DEFAULT 'user',
  content TEXT NOT NULL DEFAULT '',
  meta_json JSONB DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE projects ENABLE ROW LEVEL SECURITY;
ALTER TABLE sources ENABLE ROW LEVEL SECURITY;
ALTER TABLE documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE settings ENABLE ROW LEVEL SECURITY;
ALTER TABLE timecapsules ENABLE ROW LEVEL SECURITY;
ALTER TABLE chat_messages ENABLE ROW LEVEL SECURITY;

GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.projects TO authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.sources TO authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.documents TO authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.settings TO authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.timecapsules TO authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.chat_messages TO authenticated;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO authenticated;

CREATE POLICY projects_select_own ON projects FOR SELECT TO authenticated USING (owner_id = auth.uid());
CREATE POLICY projects_insert_own ON projects FOR INSERT TO authenticated WITH CHECK (owner_id = auth.uid());
CREATE POLICY projects_update_own ON projects FOR UPDATE TO authenticated USING (owner_id = auth.uid()) WITH CHECK (owner_id = auth.uid());
CREATE POLICY projects_delete_own ON projects FOR DELETE TO authenticated USING (owner_id = auth.uid());
CREATE POLICY sources_all_own ON sources FOR ALL TO authenticated USING (owner_id = auth.uid()) WITH CHECK (owner_id = auth.uid());
CREATE POLICY documents_all_own ON documents FOR ALL TO authenticated USING (owner_id = auth.uid()) WITH CHECK (owner_id = auth.uid());
CREATE POLICY settings_all_own ON settings FOR ALL TO authenticated USING (owner_id = auth.uid()) WITH CHECK (owner_id = auth.uid());
CREATE POLICY timecapsules_all_own ON timecapsules FOR ALL TO authenticated USING (owner_id = auth.uid()) WITH CHECK (owner_id = auth.uid());
CREATE POLICY chat_messages_all_own ON chat_messages FOR ALL TO authenticated USING (owner_id = auth.uid()) WITH CHECK (owner_id = auth.uid());
