--
-- PostgreSQL database dump
--

-- Dumped from database version 16.4
-- Dumped by pg_dump version 16.4

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: acad_course_review; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.acad_course_review (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    org_id uuid NOT NULL,
    site_id uuid NOT NULL,
    course_id uuid NOT NULL,
    session_id uuid,
    enrollment_id uuid NOT NULL,
    contact_id uuid NOT NULL,
    rating_overall smallint NOT NULL,
    rating_content smallint,
    rating_instructor smallint,
    rating_organization smallint,
    comment character varying(300),
    tags jsonb,
    is_anonymous boolean DEFAULT false NOT NULL,
    status character varying(16) DEFAULT 'pending'::character varying NOT NULL,
    hidden_reason character varying(100),
    staff_reply character varying(300),
    replied_by uuid,
    replied_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    created_by uuid,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    deleted_at timestamp with time zone,
    CONSTRAINT ck_acad_course_review_rating_content_range CHECK (((rating_content IS NULL) OR ((rating_content >= 1) AND (rating_content <= 5)))),
    CONSTRAINT ck_acad_course_review_rating_instructor_range CHECK (((rating_instructor IS NULL) OR ((rating_instructor >= 1) AND (rating_instructor <= 5)))),
    CONSTRAINT ck_acad_course_review_rating_organization_range CHECK (((rating_organization IS NULL) OR ((rating_organization >= 1) AND (rating_organization <= 5)))),
    CONSTRAINT ck_acad_course_review_rating_overall_range CHECK (((rating_overall >= 1) AND (rating_overall <= 5))),
    CONSTRAINT ck_acad_course_review_status CHECK (((status)::text = ANY ((ARRAY['visible'::character varying, 'hidden'::character varying, 'pending'::character varying])::text[]))),
    CONSTRAINT ck_acad_course_review_tags_max CHECK (((tags IS NULL) OR ((jsonb_typeof(tags) = 'array'::text) AND (jsonb_array_length(tags) <= 5))))
);


--
-- Name: alembic_version; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.alembic_version (
    version_num character varying(32) NOT NULL
);


--
-- Name: alembic_version alembic_version_pkc; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.alembic_version
    ADD CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num);


--
-- Name: acad_course_review pk_acad_course_review; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.acad_course_review
    ADD CONSTRAINT pk_acad_course_review PRIMARY KEY (id);


--
-- Name: ix_acad_course_review_contact_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_acad_course_review_contact_id ON public.acad_course_review USING btree (contact_id);


--
-- Name: ix_acad_course_review_org_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_acad_course_review_org_id ON public.acad_course_review USING btree (org_id);


--
-- Name: ix_acad_course_review_site_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_acad_course_review_site_id ON public.acad_course_review USING btree (site_id);


--
-- Name: ix_review_course_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_review_course_status ON public.acad_course_review USING btree (course_id, status);


--
-- Name: ix_review_session; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_review_session ON public.acad_course_review USING btree (session_id);


--
-- Name: uq_review_enrollment; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_review_enrollment ON public.acad_course_review USING btree (enrollment_id);


--
-- PostgreSQL database dump complete
--

