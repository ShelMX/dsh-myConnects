--
-- PostgreSQL database dump
--


-- Dumped from database version 17.6
-- Dumped by pg_dump version 17.6

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET transaction_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

--
-- Name: conn; Type: SCHEMA; Schema: -; Owner: postgres
--

CREATE SCHEMA conn;

ALTER SCHEMA conn OWNER TO postgres;

SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: access; Type: TABLE; Schema: conn; Owner: postgres
--

CREATE TABLE conn.access (
    connection uuid NOT NULL,
    user_id text NOT NULL
);

ALTER TABLE conn.access OWNER TO postgres;

--
-- Name: allowlist; Type: TABLE; Schema: conn; Owner: postgres
--

CREATE TABLE conn.allowlist (
    connection uuid NOT NULL,
    user_id bigint NOT NULL,
    username text,
    display_name text,
    note text,
    added_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE conn.allowlist OWNER TO postgres;

--
-- Name: approvals; Type: TABLE; Schema: conn; Owner: postgres
--

CREATE TABLE conn.approvals (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    connection_id uuid NOT NULL,
    provider_code text NOT NULL,
    op_id text NOT NULL,
    side text NOT NULL,
    params jsonb DEFAULT '{}'::jsonb NOT NULL,
    origin text DEFAULT 'chat'::text NOT NULL,
    requested_at timestamp with time zone DEFAULT now() NOT NULL,
    expires_at timestamp with time zone DEFAULT (now() + '01:00:00'::interval) NOT NULL,
    status text DEFAULT 'pending'::text NOT NULL,
    decided_at timestamp with time zone,
    decided_via text,
    result jsonb,
    consumed_at timestamp with time zone,
    CONSTRAINT approvals_origin_check CHECK ((origin = ANY (ARRAY['chat'::text, 'telegram'::text, 'max'::text, 'cli'::text, 'mcp'::text, 'tool'::text]))),
    CONSTRAINT approvals_side_check CHECK ((side = ANY (ARRAY['read'::text, 'write'::text, 'irreversible'::text]))),
    CONSTRAINT approvals_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'approved'::text, 'denied'::text, 'expired'::text])))
);

ALTER TABLE conn.approvals OWNER TO postgres;

--
-- Name: audit; Type: TABLE; Schema: conn; Owner: postgres
--

CREATE TABLE conn.audit (
    id bigint NOT NULL,
    at timestamp with time zone DEFAULT now() NOT NULL,
    actor text NOT NULL,
    action text NOT NULL,
    connection uuid,
    detail jsonb DEFAULT '{}'::jsonb NOT NULL
);

ALTER TABLE conn.audit OWNER TO postgres;

--
-- Name: audit_id_seq; Type: SEQUENCE; Schema: conn; Owner: postgres
--

CREATE SEQUENCE conn.audit_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE conn.audit_id_seq OWNER TO postgres;

--
-- Name: audit_id_seq; Type: SEQUENCE OWNED BY; Schema: conn; Owner: postgres
--

ALTER SEQUENCE conn.audit_id_seq OWNED BY conn.audit.id;

--
-- Name: calls; Type: TABLE; Schema: conn; Owner: postgres
--

CREATE TABLE conn.calls (
    id bigint NOT NULL,
    connection_id uuid,
    provider_code text,
    op_id text,
    side text,
    status text NOT NULL,
    code text,
    request_id text,
    origin text,
    actor text,
    ms integer,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    approval_id uuid,
    CONSTRAINT calls_status_check CHECK ((status = ANY (ARRAY['ok'::text, 'error'::text, 'denied'::text, 'approval_required'::text, 'pending'::text])))
);

ALTER TABLE conn.calls OWNER TO postgres;

--
-- Name: TABLE calls; Type: COMMENT; Schema: conn; Owner: postgres
--

COMMENT ON TABLE conn.calls IS 'каждый вызов операции: чем кончился, сколько шёл, из какого канала';

--
-- Name: calls_id_seq; Type: SEQUENCE; Schema: conn; Owner: postgres
--

CREATE SEQUENCE conn.calls_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE conn.calls_id_seq OWNER TO postgres;

--
-- Name: calls_id_seq; Type: SEQUENCE OWNED BY; Schema: conn; Owner: postgres
--

ALTER SEQUENCE conn.calls_id_seq OWNED BY conn.calls.id;

--
-- Name: checks; Type: TABLE; Schema: conn; Owner: postgres
--

CREATE TABLE conn.checks (
    id bigint NOT NULL,
    connection uuid NOT NULL,
    at timestamp with time zone DEFAULT now() NOT NULL,
    ok boolean NOT NULL,
    ms integer,
    note text
);

ALTER TABLE conn.checks OWNER TO postgres;

--
-- Name: checks_id_seq; Type: SEQUENCE; Schema: conn; Owner: postgres
--

CREATE SEQUENCE conn.checks_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE conn.checks_id_seq OWNER TO postgres;

--
-- Name: checks_id_seq; Type: SEQUENCE OWNED BY; Schema: conn; Owner: postgres
--

ALTER SEQUENCE conn.checks_id_seq OWNED BY conn.checks.id;

--
-- Name: connections; Type: TABLE; Schema: conn; Owner: postgres
--

CREATE TABLE conn.connections (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    provider text NOT NULL,
    label text NOT NULL,
    scope_kind text DEFAULT 'common'::text NOT NULL,
    owner_user text DEFAULT 'owner'::text NOT NULL,
    transport text DEFAULT 'direct'::text NOT NULL,
    settings jsonb DEFAULT '{}'::jsonb NOT NULL,
    status text DEFAULT 'unchecked'::text NOT NULL,
    last_check_at timestamp with time zone,
    last_check_note text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    description text DEFAULT ''::text NOT NULL,
    last_used_at timestamp with time zone,
    CONSTRAINT connections_scope_kind_check CHECK ((scope_kind = ANY (ARRAY['common'::text, 'personal'::text]))),
    CONSTRAINT connections_status_check CHECK ((status = ANY (ARRAY['unchecked'::text, 'ok'::text, 'fail'::text]))),
    CONSTRAINT connections_transport_check CHECK ((transport = ANY (ARRAY['direct'::text, 'vps'::text])))
);

ALTER TABLE conn.connections OWNER TO postgres;

--
-- Name: operations; Type: TABLE; Schema: conn; Owner: postgres
--

CREATE TABLE conn.operations (
    provider_code text NOT NULL,
    op_id text NOT NULL,
    title text NOT NULL,
    side text NOT NULL,
    params jsonb DEFAULT '{}'::jsonb NOT NULL,
    service_limit jsonb DEFAULT '{}'::jsonb NOT NULL,
    docs_anchor text,
    checked_on date,
    CONSTRAINT operations_side_check CHECK ((side = ANY (ARRAY['read'::text, 'write'::text, 'irreversible'::text])))
);

ALTER TABLE conn.operations OWNER TO postgres;

--
-- Name: COLUMN operations.side; Type: COMMENT; Schema: conn; Owner: postgres
--

COMMENT ON COLUMN conn.operations.side IS 'read — без следов; write — меняет данные; irreversible — видно снаружи (письмо, пост, публикация)';

--
-- Name: COLUMN operations.service_limit; Type: COMMENT; Schema: conn; Owner: postgres
--

COMMENT ON COLUMN conn.operations.service_limit IS 'лимит сервиса из документации: {requests, per, checked}';

--
-- Name: providers; Type: TABLE; Schema: conn; Owner: postgres
--

CREATE TABLE conn.providers (
    code text NOT NULL,
    title text NOT NULL,
    category text NOT NULL,
    transport text DEFAULT 'direct'::text NOT NULL,
    check_kind text NOT NULL,
    check_url text,
    check_hint text,
    secret_fields text[] DEFAULT '{}'::text[] NOT NULL,
    notes text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    is_custom boolean DEFAULT false NOT NULL,
    check_header text,
    docs_url text,
    support_url text,
    support_note text,
    ops_note text,
    available boolean DEFAULT true NOT NULL,
    capabilities jsonb DEFAULT '{}'::jsonb NOT NULL,
    CONSTRAINT providers_transport_check CHECK ((transport = ANY (ARRAY['direct'::text, 'vps'::text])))
);

ALTER TABLE conn.providers OWNER TO postgres;

--
-- Name: COLUMN providers.docs_url; Type: COMMENT; Schema: conn; Owner: postgres
--

COMMENT ON COLUMN conn.providers.docs_url IS 'документация API провайдера (URL)';

--
-- Name: COLUMN providers.support_url; Type: COMMENT; Schema: conn; Owner: postgres
--

COMMENT ON COLUMN conn.providers.support_url IS 'где просить помощь (URL)';

--
-- Name: COLUMN providers.support_note; Type: COMMENT; Schema: conn; Owner: postgres
--

COMMENT ON COLUMN conn.providers.support_note IS 'как обращаться в техподдержку словами';

--
-- Name: secrets; Type: TABLE; Schema: conn; Owner: postgres
--

CREATE TABLE conn.secrets (
    connection uuid NOT NULL,
    name text NOT NULL,
    cipher text NOT NULL,
    hint text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    rotated_at timestamp with time zone
);

ALTER TABLE conn.secrets OWNER TO postgres;

--
-- Name: users; Type: TABLE; Schema: conn; Owner: postgres
--

CREATE TABLE conn.users (
    id text NOT NULL,
    title text NOT NULL,
    kind text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT users_kind_check CHECK ((kind = ANY (ARRAY['owner'::text, 'member'::text])))
);

ALTER TABLE conn.users OWNER TO postgres;

--
-- Name: audit id; Type: DEFAULT; Schema: conn; Owner: postgres
--

ALTER TABLE ONLY conn.audit ALTER COLUMN id SET DEFAULT nextval('conn.audit_id_seq'::regclass);

--
-- Name: calls id; Type: DEFAULT; Schema: conn; Owner: postgres
--

ALTER TABLE ONLY conn.calls ALTER COLUMN id SET DEFAULT nextval('conn.calls_id_seq'::regclass);

--
-- Name: checks id; Type: DEFAULT; Schema: conn; Owner: postgres
--

ALTER TABLE ONLY conn.checks ALTER COLUMN id SET DEFAULT nextval('conn.checks_id_seq'::regclass);

--
-- Name: access access_pkey; Type: CONSTRAINT; Schema: conn; Owner: postgres
--

ALTER TABLE ONLY conn.access
    ADD CONSTRAINT access_pkey PRIMARY KEY (connection, user_id);

--
-- Name: allowlist allowlist_pkey; Type: CONSTRAINT; Schema: conn; Owner: postgres
--

ALTER TABLE ONLY conn.allowlist
    ADD CONSTRAINT allowlist_pkey PRIMARY KEY (connection, user_id);

--
-- Name: approvals approvals_pkey; Type: CONSTRAINT; Schema: conn; Owner: postgres
--

ALTER TABLE ONLY conn.approvals
    ADD CONSTRAINT approvals_pkey PRIMARY KEY (id);

--
-- Name: audit audit_pkey; Type: CONSTRAINT; Schema: conn; Owner: postgres
--

ALTER TABLE ONLY conn.audit
    ADD CONSTRAINT audit_pkey PRIMARY KEY (id);

--
-- Name: calls calls_pkey; Type: CONSTRAINT; Schema: conn; Owner: postgres
--

ALTER TABLE ONLY conn.calls
    ADD CONSTRAINT calls_pkey PRIMARY KEY (id);

--
-- Name: checks checks_pkey; Type: CONSTRAINT; Schema: conn; Owner: postgres
--

ALTER TABLE ONLY conn.checks
    ADD CONSTRAINT checks_pkey PRIMARY KEY (id);

--
-- Name: connections connections_pkey; Type: CONSTRAINT; Schema: conn; Owner: postgres
--

ALTER TABLE ONLY conn.connections
    ADD CONSTRAINT connections_pkey PRIMARY KEY (id);

--
-- Name: connections connections_provider_label_key; Type: CONSTRAINT; Schema: conn; Owner: postgres
--

ALTER TABLE ONLY conn.connections
    ADD CONSTRAINT connections_provider_label_key UNIQUE (provider, label);

--
-- Name: operations operations_pkey; Type: CONSTRAINT; Schema: conn; Owner: postgres
--

ALTER TABLE ONLY conn.operations
    ADD CONSTRAINT operations_pkey PRIMARY KEY (provider_code, op_id);

--
-- Name: providers providers_pkey; Type: CONSTRAINT; Schema: conn; Owner: postgres
--

ALTER TABLE ONLY conn.providers
    ADD CONSTRAINT providers_pkey PRIMARY KEY (code);

--
-- Name: secrets secrets_pkey; Type: CONSTRAINT; Schema: conn; Owner: postgres
--

ALTER TABLE ONLY conn.secrets
    ADD CONSTRAINT secrets_pkey PRIMARY KEY (connection, name);

--
-- Name: users users_pkey; Type: CONSTRAINT; Schema: conn; Owner: postgres
--

ALTER TABLE ONLY conn.users
    ADD CONSTRAINT users_pkey PRIMARY KEY (id);

--
-- Name: approvals_pending; Type: INDEX; Schema: conn; Owner: postgres
--

CREATE INDEX approvals_pending ON conn.approvals USING btree (status, requested_at DESC);

--
-- Name: audit_at; Type: INDEX; Schema: conn; Owner: postgres
--

CREATE INDEX audit_at ON conn.audit USING btree (at DESC);

--
-- Name: calls_by_connection; Type: INDEX; Schema: conn; Owner: postgres
--

CREATE INDEX calls_by_connection ON conn.calls USING btree (connection_id, created_at DESC);

--
-- Name: calls_recent; Type: INDEX; Schema: conn; Owner: postgres
--

CREATE INDEX calls_recent ON conn.calls USING btree (created_at DESC);

--
-- Name: checks_connection_at; Type: INDEX; Schema: conn; Owner: postgres
--

CREATE INDEX checks_connection_at ON conn.checks USING btree (connection, at DESC);

--
-- Name: connections_provider_idx; Type: INDEX; Schema: conn; Owner: postgres
--

CREATE INDEX connections_provider_idx ON conn.connections USING btree (provider);

--
-- Name: connections_scope; Type: INDEX; Schema: conn; Owner: postgres
--

CREATE INDEX connections_scope ON conn.connections USING btree (scope_kind, provider);

--
-- Name: access access_connection_fkey; Type: FK CONSTRAINT; Schema: conn; Owner: postgres
--

ALTER TABLE ONLY conn.access
    ADD CONSTRAINT access_connection_fkey FOREIGN KEY (connection) REFERENCES conn.connections(id) ON DELETE CASCADE;

--
-- Name: access access_user_id_fkey; Type: FK CONSTRAINT; Schema: conn; Owner: postgres
--

ALTER TABLE ONLY conn.access
    ADD CONSTRAINT access_user_id_fkey FOREIGN KEY (user_id) REFERENCES conn.users(id);

--
-- Name: allowlist allowlist_connection_fkey; Type: FK CONSTRAINT; Schema: conn; Owner: postgres
--

ALTER TABLE ONLY conn.allowlist
    ADD CONSTRAINT allowlist_connection_fkey FOREIGN KEY (connection) REFERENCES conn.connections(id) ON DELETE CASCADE;

--
-- Name: approvals approvals_connection_id_fkey; Type: FK CONSTRAINT; Schema: conn; Owner: postgres
--

ALTER TABLE ONLY conn.approvals
    ADD CONSTRAINT approvals_connection_id_fkey FOREIGN KEY (connection_id) REFERENCES conn.connections(id) ON DELETE CASCADE;

--
-- Name: calls calls_approval_id_fkey; Type: FK CONSTRAINT; Schema: conn; Owner: postgres
--

ALTER TABLE ONLY conn.calls
    ADD CONSTRAINT calls_approval_id_fkey FOREIGN KEY (approval_id) REFERENCES conn.approvals(id) ON DELETE SET NULL;

--
-- Name: calls calls_connection_id_fkey; Type: FK CONSTRAINT; Schema: conn; Owner: postgres
--

ALTER TABLE ONLY conn.calls
    ADD CONSTRAINT calls_connection_id_fkey FOREIGN KEY (connection_id) REFERENCES conn.connections(id) ON DELETE SET NULL;

--
-- Name: checks checks_connection_fkey; Type: FK CONSTRAINT; Schema: conn; Owner: postgres
--

ALTER TABLE ONLY conn.checks
    ADD CONSTRAINT checks_connection_fkey FOREIGN KEY (connection) REFERENCES conn.connections(id) ON DELETE CASCADE;

--
-- Name: connections connections_owner_user_fkey; Type: FK CONSTRAINT; Schema: conn; Owner: postgres
--

ALTER TABLE ONLY conn.connections
    ADD CONSTRAINT connections_owner_user_fkey FOREIGN KEY (owner_user) REFERENCES conn.users(id);

--
-- Name: connections connections_provider_fkey; Type: FK CONSTRAINT; Schema: conn; Owner: postgres
--

ALTER TABLE ONLY conn.connections
    ADD CONSTRAINT connections_provider_fkey FOREIGN KEY (provider) REFERENCES conn.providers(code);

--
-- Name: operations operations_provider_code_fkey; Type: FK CONSTRAINT; Schema: conn; Owner: postgres
--

ALTER TABLE ONLY conn.operations
    ADD CONSTRAINT operations_provider_code_fkey FOREIGN KEY (provider_code) REFERENCES conn.providers(code) ON DELETE CASCADE;

--
-- Name: secrets secrets_connection_fkey; Type: FK CONSTRAINT; Schema: conn; Owner: postgres
--

ALTER TABLE ONLY conn.secrets
    ADD CONSTRAINT secrets_connection_fkey FOREIGN KEY (connection) REFERENCES conn.connections(id) ON DELETE CASCADE;

--
-- Name: SCHEMA conn; Type: ACL; Schema: -; Owner: postgres
--


--
-- Name: TABLE access; Type: ACL; Schema: conn; Owner: postgres
--


--
-- Name: TABLE allowlist; Type: ACL; Schema: conn; Owner: postgres
--


--
-- Name: TABLE approvals; Type: ACL; Schema: conn; Owner: postgres
--


--
-- Name: TABLE audit; Type: ACL; Schema: conn; Owner: postgres
--


--
-- Name: TABLE calls; Type: ACL; Schema: conn; Owner: postgres
--


--
-- Name: TABLE checks; Type: ACL; Schema: conn; Owner: postgres
--


--
-- Name: TABLE connections; Type: ACL; Schema: conn; Owner: postgres
--


--
-- Name: TABLE operations; Type: ACL; Schema: conn; Owner: postgres
--


--
-- Name: TABLE providers; Type: ACL; Schema: conn; Owner: postgres
--


--
-- Name: TABLE secrets; Type: ACL; Schema: conn; Owner: postgres
--


--
-- Name: TABLE users; Type: ACL; Schema: conn; Owner: postgres
--


--
-- PostgreSQL database dump complete
--

