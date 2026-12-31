CREATE OR REPLACE FUNCTION reco.verify_result(p_job uuid) RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
DECLARE w design.preference_weights; lim int;
BEGIN
 SELECT p.* INTO STRICT w FROM ops.jobs j JOIN reco.runs r USING(run_id) JOIN design.preference_weights p USING(weight_id) WHERE j.job_id=p_job;
 SELECT d.commute_limit_min INTO STRICT lim FROM design.design_revisions d WHERE d.revision_id=w.revision_id;
 IF EXISTS(SELECT FROM (SELECT total_rank,row_number() OVER(ORDER BY total_score DESC,dong) n FROM reco.candidates WHERE job_id=p_job AND evaluation_status='RANKED') a WHERE total_rank<>n)
 THEN RAISE EXCEPTION 'rank mismatch' USING ERRCODE='23514'; END IF;
 IF EXISTS(SELECT FROM reco.candidates WHERE job_id=p_job AND evaluation_status='RANKED' AND abs(total_score-(CASE WHEN w.housing_cost_weight>0 THEN w.housing_cost_weight*housing_score ELSE 0 END
  +CASE WHEN w.commute_weight>0 THEN w.commute_weight*commute_score ELSE 0 END+CASE WHEN w.facility_weight>0 THEN w.facility_weight*facility_score ELSE 0 END))>0.0002)
 THEN RAISE EXCEPTION 'score mismatch' USING ERRCODE='23514'; END IF;
 IF EXISTS(SELECT FROM reco.candidates WHERE job_id=p_job AND evaluation_status='OVER_LIMIT' AND (avg_minutes IS NULL OR avg_minutes<=lim))
 THEN RAISE EXCEPTION 'over limit mismatch' USING ERRCODE='23514'; END IF;
 IF EXISTS(SELECT FROM reco.candidates WHERE job_id=p_job AND evaluation_status IN ('UNKNOWN','UNSCORABLE') AND avg_minutes<=lim AND (w.housing_cost_weight=0 OR housing_score IS NOT NULL)
  AND (w.commute_weight=0 OR commute_score IS NOT NULL) AND (w.facility_weight=0 OR facility_score IS NOT NULL)) THEN RAISE EXCEPTION 'scorable candidate hidden' USING ERRCODE='23514'; END IF;
 IF EXISTS(SELECT FROM reco.candidates c LEFT JOIN reco.points t USING(item_id) WHERE c.job_id=p_job AND c.evaluation_status IN ('RANKED','OVER_LIMIT') GROUP BY c.item_id,c.avg_minutes
  HAVING abs(coalesce(sum(t.point_weight),0)-1)>0.00001 OR coalesce(sum(t.point_weight) FILTER(WHERE t.commute_minutes IS NOT NULL),0)<0.8-0.00001
  OR abs(c.avg_minutes - sum(t.commute_minutes*t.point_weight)/nullif(sum(t.point_weight) FILTER (WHERE t.commute_minutes IS NOT NULL),0))>0.01
  OR c.avg_minutes NOT BETWEEN min(t.commute_minutes)-0.01 AND max(t.commute_minutes)+0.01)
 THEN RAISE EXCEPTION 'point evidence' USING ERRCODE='23514'; END IF;
 IF EXISTS(SELECT FROM reco.candidates c WHERE c.job_id=p_job AND c.evaluation_status='RANKED' AND
   (c.within_limits IS NULL OR (w.housing_cost_weight>0 AND c.housing_score IS NULL) OR (w.facility_weight>0 AND c.facility_score IS NULL)
   OR (w.commute_weight>0 AND c.commute_score IS NULL) OR c.avg_minutes IS NULL OR c.avg_minutes>lim)) THEN RAISE EXCEPTION 'invalid evidence'; END IF;

 IF EXISTS (
   WITH ranked AS (
     SELECT c.item_id,c.total_rank,c.within_limits,
       (c.dong=ANY(coalesce(v.selected_dong_codes,v.preferred_dongs))
        OR left(c.dong,5)=ANY(coalesce(v.selected_gu_codes,ARRAY[]::text[]))) AND r.api_created AS selected
     FROM reco.candidates c JOIN reco.runs r USING(run_id)
     JOIN design.design_revisions v USING(revision_id)
     WHERE c.job_id=p_job AND c.evaluation_status='RANKED'
   ), expanded AS (
     SELECT item_id,total_rank,scope,kind
     FROM ranked CROSS JOIN (VALUES ('SEOUL'),('SELECTED')) scopes(scope)
                 CROSS JOIN (VALUES ('DEFAULT'),('WITHIN_LIMITS')) kinds(kind)
     WHERE (scope='SEOUL' OR selected) AND (kind='DEFAULT' OR within_limits)
   ), want AS (
     SELECT item_id,scope,kind,row_number() OVER (PARTITION BY scope,kind ORDER BY total_rank) AS rank
     FROM expanded
   ), got AS (
     SELECT item_id,region_scope AS scope,list_type AS kind,list_rank AS rank FROM reco.items WHERE job_id=p_job
   )
   SELECT FROM (SELECT * FROM want WHERE rank<=3) a FULL JOIN got b USING(item_id,scope,kind,rank)
   WHERE a.item_id IS NULL OR b.item_id IS NULL
 ) THEN RAISE EXCEPTION 'list mismatch' USING ERRCODE='23514'; END IF;
END $$;

CREATE TABLE ops.api_worker_heartbeat (
    service text PRIMARY KEY CHECK(service='recommendation'),
    seen_at timestamptz NOT NULL
);
GRANT SELECT ON ops.api_worker_heartbeat TO eh_r3_api;
GRANT SELECT,INSERT,UPDATE ON ops.api_worker_heartbeat TO eh_r3_worker;

-- Return public citation metadata without exposing legal chunk bodies or identifiers supplied by the caller.
CREATE FUNCTION chat.published_message_citations(p_messages uuid[])
RETURNS TABLE(message_id uuid,citation_id uuid,title text,reference text,url text,effective_date date)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT m.message_id,c.chunk_id,s.title,c.locator,s.uri,s.effective_on
 FROM chat.messages m
 JOIN auth.users u ON u.user_id=m.user_id AND u.status='ACTIVE'
 JOIN LATERAL unnest(m.citation_ids) WITH ORDINALITY ids(id,position) ON true
 JOIN rag.legal_chunks c ON c.chunk_id=ids.id
 JOIN rag.sources s USING(source_id)
 WHERE m.user_id=auth.actor() AND m.speaker='ASSISTANT' AND m.message_id=ANY(p_messages)
   AND s.approved_at<=now() AND s.effective_on IS NOT NULL
 ORDER BY m.message_id,ids.position
$$;
REVOKE ALL ON FUNCTION chat.published_message_citations(uuid[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION chat.published_message_citations(uuid[]) TO eh_r3_api;
