#!/usr/bin/env bash
# Tests de tolérance aux pannes du cluster Cassandra (3 nœuds, facteur de réplication 3).
# À lancer DANS la VM (kubectl doit voir le namespace "mobility").
# Chaque scénario lit les mêmes données avec les niveaux de cohérence ONE, QUORUM et ALL.
#   ONE    : 1 réplique doit répondre
#   QUORUM : 2 répliques sur 3
#   ALL    : les 3 répliques

set -u
NS=mobility
K="kubectl -n $NS"
QUERY="SELECT count(*) FROM mobility.vehicle_snapshots;"

titre() { echo; echo "=================================================================="; echo "$1"; echo "=================================================================="; }

etat() {
  echo "--- nodetool status (vu depuis cassandra-0)"
  $K exec cassandra-0 -- nodetool status 2>/dev/null | grep -E "^(UN|DN|UJ|UL|DL)" || echo "(nodetool indisponible)"
}

lire() {
  for niveau in ONE QUORUM ALL; do
    resultat=$($K exec cassandra-0 -- cqlsh --request-timeout=20 -e "CONSISTENCY $niveau; $QUERY" 2>&1)
    if echo "$resultat" | grep -qiE "unavailable|error|timeout|NoHostAvailable"; then
      echo "  $niveau   -> ÉCHEC : $(echo "$resultat" | grep -iE 'unavailable|error|timeout' | head -1 | cut -c1-140)"
    else
      nb=$(echo "$resultat" | grep -E '^ +[0-9]+ *$' | tr -d ' ')
      echo "  $niveau   -> OK ($nb lignes)"
    fi
  done
}

attendre_pret() {
  $K wait --for=condition=ready "pod/$1" --timeout=400s >/dev/null && echo "  $1 est de nouveau prêt"
}

date "+Début des tests : %d/%m/%Y %H:%M:%S"

titre "Scénario 1 - Cluster sain (3 nœuds)"
etat
lire

titre "Scénario 2 - Panne d'un nœud : suppression du pod cassandra-2"
$K delete pod cassandra-2 --wait=false
# On attend que les autres nœuds voient vraiment cassandra-2 "DN" (Down) avant de lire,
# sinon la lecture peut passer avant que la panne soit détectée.
for i in $(seq 1 30); do
  $K exec cassandra-0 -- nodetool status 2>/dev/null | grep -q "^DN" && break
  sleep 2
done
etat
lire
echo "  Attendu : ONE et QUORUM fonctionnent (2 nœuds sur 3), ALL échoue."

titre "Scénario 3 - Écriture pendant la panne (ETL en QUORUM)"
JOB=etl-pendant-panne-$(date +%s)
$K create job --from=cronjob/etl "$JOB" >/dev/null
if $K wait --for=condition=complete "job/$JOB" --timeout=240s >/dev/null 2>&1; then
  echo "  ETL terminé avec succès malgré la panne :"
  $K logs "job/$JOB" | tail -3 | sed 's/^/    /'
else
  echo "  ETL en échec :"
  $K logs "job/$JOB" | tail -5 | sed 's/^/    /'
fi

titre "Scénario 4 - Retour du nœud (recréé automatiquement par le StatefulSet)"
attendre_pret cassandra-2
sleep 20
etat
lire
echo "  Attendu : le pod revient avec le même nom et le même disque (PVC), ALL refonctionne."

titre "Scénario 5 - Panne de deux nœuds (StatefulSet réduit à 1 réplica)"
$K scale statefulset cassandra --replicas=1
$K wait --for=delete pod/cassandra-2 --timeout=300s >/dev/null 2>&1
$K wait --for=delete pod/cassandra-1 --timeout=300s >/dev/null 2>&1
sleep 20
etat
lire
echo "  Attendu : seul ONE fonctionne (1 nœud sur 3), QUORUM et ALL échouent."

titre "Retour à la normale (3 réplicas)"
$K scale statefulset cassandra --replicas=3
attendre_pret cassandra-1
attendre_pret cassandra-2
sleep 20
etat
lire

date "+Fin des tests : %d/%m/%Y %H:%M:%S"
