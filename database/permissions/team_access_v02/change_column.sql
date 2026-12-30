CREATE FUNCTION dev_change.change_column(target_name text, op text, col text, arg text, why text)
RETURNS bigint LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp
SET lock_timeout='4s' SET row_security=on AS $body$
DECLARE
 ns name; tab name; rel oid; a smallint; prev text; q text; stmt text; id bigint;
 used boolean; typ text; action text:=upper(op);
 reserved constant text:='(^id$|_id$|_ids$|cipher|token|password|hash|secret|email|phone|address|approved|published|verified|version|owner|^user_|^actor|^role|^status$|^created_at$|^updated_at$|^body$|^locator$|^safe_text$|^ordinal$|^evidence|^tableoid$|^ctid$|^xmin$|^xmax$|^cmin$|^cmax$)';
BEGIN
 IF current_database()<>'escapehome_dev_v08' OR session_user NOT IN ('dev_backend','dev_model')
 OR current_setting('role') NOT IN ('none',session_user::text)
 THEN RAISE EXCEPTION 'Use your own development login'; END IF;
 SELECT s.schema_name,s.table_name INTO ns,tab FROM dev_change.scope s
 WHERE s.login=session_user AND s.schema_name::text||'.'||s.table_name::text=target_name;
 IF NOT FOUND THEN RAISE EXCEPTION 'Target outside assigned area'; END IF;
 IF why IS NULL OR length(btrim(why)) NOT BETWEEN 4 AND 300 OR why ~ '[[:cntrl:]]'
 OR action IS NULL OR action NOT IN ('ADD','RENAME','TYPE','DROP')
 OR col IS NULL OR col COLLATE "C" !~ '^[a-z][a-z0-9_]{0,62}$' OR col ~ reserved
 THEN RAISE EXCEPTION 'Invalid reason, operation or protected column'; END IF;
 IF action IN ('ADD','TYPE') THEN
 typ:=lower(btrim(arg));
 IF typ IS NULL OR typ NOT IN ('text','integer','bigint','smallint','boolean','numeric','double precision','date','timestamp','timestamptz','jsonb','uuid','text[]','integer[]','real[]')
 THEN RAISE EXCEPTION 'Type not allowed'; END IF;
 ELSIF action='RENAME' AND (arg IS NULL OR arg COLLATE "C" !~ '^[a-z][a-z0-9_]{0,62}$' OR arg ~ reserved) THEN
 RAISE EXCEPTION 'Invalid or protected new name';
 ELSIF action='DROP' AND arg IS NOT NULL THEN RAISE EXCEPTION 'DROP requires NULL argument';
 END IF;
 q:=format('%I.%I',ns,tab);
 EXECUTE format('LOCK TABLE ONLY %s IN ACCESS EXCLUSIVE MODE',q);
 SELECT c.oid INTO rel FROM pg_class c WHERE c.oid=q::regclass AND c.relkind='r'
 AND c.relowner=current_user::regrole AND NOT c.relispartition AND NOT c.relhassubclass;
 IF NOT FOUND THEN RAISE EXCEPTION 'Unexpected table owner or kind'; END IF;
 SELECT attnum,format_type(atttypid,atttypmod) INTO a,prev FROM pg_attribute
 WHERE attrelid=rel AND attname=col AND attnum>0 AND NOT attisdropped;
 IF action='ADD' THEN
 IF a IS NOT NULL THEN RAISE EXCEPTION 'Column exists'; END IF;
 stmt:=format('ALTER TABLE ONLY %s ADD COLUMN %I %s',q,col,typ);
 ELSE
 IF a IS NULL OR EXISTS(SELECT FROM pg_attribute WHERE attrelid=rel AND attnum=a AND
 (attidentity<>'' OR attgenerated<>'' OR attacl IS NOT NULL OR atthasdef OR attnotnull))
 OR EXISTS(SELECT FROM pg_depend WHERE refclassid='pg_class'::regclass AND refobjid=rel AND refobjsubid=a)
 OR EXISTS(SELECT FROM pg_constraint WHERE conrelid=rel AND a=ANY(conkey))
 OR EXISTS(SELECT FROM pg_index WHERE indrelid=rel AND a=ANY(indkey))
 THEN RAISE EXCEPTION 'Missing column or protected dependency. Use reviewed migration.'; END IF;
 IF action IN ('DROP','TYPE') THEN
 EXECUTE format('SELECT EXISTS(SELECT FROM ONLY %s WHERE %I IS NOT NULL)',q,col) INTO used;
 IF used AND NOT (action='TYPE' AND ((prev='integer' AND typ IN ('bigint','numeric')) OR (prev='smallint' AND typ IN ('integer','bigint','numeric')) OR (prev='bigint' AND typ='numeric') OR (prev LIKE 'character varying%' AND typ='text'))) THEN RAISE EXCEPTION 'Column has data. Use reviewed migration.'; END IF;
 END IF;
 IF action='DROP' THEN
 stmt:=format('ALTER TABLE ONLY %s DROP COLUMN %I RESTRICT',q,col);
 ELSIF action='TYPE' THEN
 stmt:=format('ALTER TABLE ONLY %s ALTER COLUMN %I TYPE %s',q,col,typ);
 ELSE
 stmt:=format('ALTER TABLE ONLY %s RENAME COLUMN %I TO %I',q,col,arg);
 END IF;
 END IF;
 EXECUTE stmt;
 INSERT INTO dev_change.history(actor,target,operation,column_name,old_type,argument,reason,executed_sql)
 VALUES(session_user,target_name,action,col,prev,arg,btrim(why),stmt) RETURNING change_id INTO id;
 RETURN id;
END $body$;
REVOKE ALL ON FUNCTION dev_change.change_column(text,text,text,text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION dev_change.change_column(text,text,text,text,text) TO dev_backend,dev_model;
