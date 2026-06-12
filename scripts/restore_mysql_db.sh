#!/usr/bin/env bash
# Reimporta i tablespace .ibd (MySQL 8.0.42, cartella stock_data_db/) in un
# MySQL dockerizzato, tabella per tabella:
#   CREATE TABLE (schema ricavato dall'SDI con scripts/extract_sdi.py)
#   ALTER TABLE ... DISCARD TABLESPACE
#   copia del .ibd nel datadir
#   ALTER TABLE ... IMPORT TABLESPACE
# Rilanciabile: le tabelle gia' leggibili vengono saltate.
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
CONTAINER=tpo-mysql
DB=stock_data_db
PASS=tpo
PORT=3307

if ! docker ps --format '{{.Names}}' | grep -qx "$CONTAINER"; then
  if docker ps -a --format '{{.Names}}' | grep -qx "$CONTAINER"; then
    docker start "$CONTAINER" >/dev/null
  else
    docker run -d --name "$CONTAINER" \
      -e MYSQL_ROOT_PASSWORD="$PASS" -e MYSQL_DATABASE="$DB" \
      -v "$PROJECT_DIR/stock_data_db:/import:ro" \
      -v tpo_mysql_data:/var/lib/mysql \
      -p 127.0.0.1:$PORT:3306 \
      mysql:8.0.42 --skip-log-bin >/dev/null
  fi
fi

echo "Attendo che MySQL sia pronto..."
# mysqladmin ping risponde gia' durante l'init (server temporaneo, database
# non ancora creato): bisogna attendere che il DB sia interrogabile.
until docker exec "$CONTAINER" mysql -uroot -p"$PASS" -e "USE $DB" >/dev/null 2>&1; do
  sleep 2
done

docker exec -i "$CONTAINER" bash -s <<'EOS'
set -u
PASS=tpo; DB=stock_data_db
ok=0; fail=0; skip=0; n=0
total=$(ls /import/*.ibd | wc -l)
for f in /import/*.ibd; do
  t=$(basename "$f" .ibd)
  n=$((n+1))
  # gia' importata e leggibile? salta
  if mysql -uroot -p"$PASS" "$DB" -N -e "SELECT 1 FROM \`$t\` LIMIT 1" >/dev/null 2>&1; then
    skip=$((skip+1)); continue
  fi
  mysql -uroot -p"$PASS" "$DB" -e "DROP TABLE IF EXISTS \`$t\`" 2>/dev/null
  rm -f "/var/lib/mysql/$DB/$t.ibd"
  if ! mysql -uroot -p"$PASS" "$DB" 2>/tmp/err_create_$t <<SQL
CREATE TABLE \`$t\` (
  \`date\` datetime DEFAULT NULL,
  \`open\` double DEFAULT NULL,
  \`high\` double DEFAULT NULL,
  \`low\` double DEFAULT NULL,
  \`close\` double DEFAULT NULL,
  \`volume\` double DEFAULT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci ROW_FORMAT=DYNAMIC;
ALTER TABLE \`$t\` DISCARD TABLESPACE;
SQL
  then
    echo "FAIL create $t: $(cat /tmp/err_create_$t)"; fail=$((fail+1)); continue
  fi
  cp "/import/$t.ibd" "/var/lib/mysql/$DB/$t.ibd"
  chown mysql:mysql "/var/lib/mysql/$DB/$t.ibd"
  if mysql -uroot -p"$PASS" "$DB" -e "ALTER TABLE \`$t\` IMPORT TABLESPACE" 2>/tmp/err_import_$t; then
    ok=$((ok+1))
  else
    echo "FAIL import $t: $(cat /tmp/err_import_$t)"
    mysql -uroot -p"$PASS" "$DB" -e "DROP TABLE IF EXISTS \`$t\`" 2>/dev/null
    rm -f "/var/lib/mysql/$DB/$t.ibd"
    fail=$((fail+1))
  fi
  if [ $((n % 50)) -eq 0 ]; then echo "...$n/$total (ok=$ok fail=$fail skip=$skip)"; fi
done
echo "COMPLETATO: ok=$ok fail=$fail skip=$skip su $total"
EOS
