SELECT current_database() AS db,current_user AS login,
 (SELECT count(*) FROM ref.admin_dongs) AS dongs,
 (SELECT count(*) FROM core.rent_transactions) AS rents,
 (SELECT count(*) FROM core.facilities) AS facilities,
 (SELECT count(*) FROM policy.youth_policies) AS policies;
