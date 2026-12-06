# Real-Time Urban Mobility Intelligence

Projet individuel – M2 DE2 – EFREI – Intégration et déploiement continu
Chaima Astitou

Le but du projet est de superviser la flotte Dott (trottinettes et vélos électriques) à Paris :
récupérer les données toutes les 10 minutes, les stocker, les exposer dans une API et un dashboard,
et automatiser tout le cycle avec une chaîne CI/CD jusqu'au déploiement sur Kubernetes.

## Architecture

```mermaid
flowchart LR
    D[Dott GBFS] --> E[ETL - CronJob]
    M[Open-Meteo] --> E
    E --> P[(PostgreSQL)]
    E --> C[(Cassandra x3)]
    P --> A[API FastAPI]
    A --> S[Dashboard Streamlit]
    A -- /metrics --> PR[Prometheus] --> G[Grafana]
```

- L'ETL récupère les véhicules Dott et la météo, nettoie les données et les écrit dans les deux bases.
- PostgreSQL garde l'état actuel de la flotte. L'API lit uniquement dans PostgreSQL.
- Cassandra garde l'historique de tous les relevés (30 jours), sur 3 nœuds.
- Le dashboard Streamlit appelle l'API : KPI, carte de Paris avec la couleur selon la batterie, graphiques, filtres.

Tout tourne sur une VM Ubuntu (Multipass) sur mon Mac : k3s pour l'application,
Docker Compose pour Jenkins et SonarQube.

## Organisation du code

- `data_pipeline/` : l'ETL (transformation, chargement PostgreSQL et Cassandra)
- `backend/` : l'API FastAPI (le SQL est regroupé dans `repository.py`)
- `frontend/` : le dashboard Streamlit
- `tests/` : les tests pytest
- `docker/` : les 3 Dockerfiles
- `k8s/` : les manifests Kubernetes
- `infra/` : création de la VM, Jenkins et SonarQube
- `scripts/` : les tests de panne Cassandra
- `Jenkinsfile` : le pipeline

## Les données

Sources : le flux `free_bike_status` de Dott (GBFS) et l'API Open-Meteo (licence CC BY 4.0).

Ce que fait la transformation :
- j'enlève les véhicules sans identifiant, sans position ou en dehors de Paris, et les doublons ;
- la batterie arrive entre 0 et 1, je la passe en pourcentage ; l'autonomie arrive en mètres, je la passe en km ;
- je classe la batterie en critique (< 20 %), faible (< 40 %), correct ou inconnu.

Deux choses que j'ai remarquées :
- le flux public ne contient que les véhicules disponibles, donc « désactivés » et « réservés » sont toujours à 0 ;
- les identifiants changent après chaque trajet, donc on ne peut pas suivre un véhicule dans le temps.

Dans Cassandra, la table est partitionnée par jour et par heure : une partition contient une heure
de relevés, ce qui évite d'avoir des partitions énormes. J'écris en QUORUM.

## L'API

Documentation Swagger : http://192.168.252.2:30080/docs

- `/api/health/live` et `/api/health` : santé (le deuxième vérifie aussi la base)
- `/api/vehicles` (avec filtres), `/api/vehicles/critical`, `/api/vehicles/types`, `/api/vehicles/{id}`
- `/api/stats/kpis`, `/battery-distribution`, `/range-distribution`, `/status`, `/history`
- `/metrics` : métriques pour Prometheus

## Lancer le projet

En local :
```bash
cp .env.example .env
docker compose up -d --build
```
API sur http://localhost:8000/docs et dashboard sur http://localhost:8501.

Tests :
```bash
pip install -r requirements.txt
pytest -q --cov=data_pipeline --cov=backend --cov=frontend
```

Sur la VM : `infra/vm/setup-vm.sh` crée la VM avec k3s et Docker, puis
`docker compose up -d` dans `infra/ci` lance Jenkins et SonarQube.
Les mots de passe sont créés à la main dans des Secrets Kubernetes (`mobility-secrets`,
`grafana-admin`), ils ne sont jamais dans Git. Après ça, c'est Jenkins qui déploie.

Variables d'environnement :

| Variable | Utilisée par | Rôle |
|---|---|---|
| `DATABASE_URL` | ETL, API | Connexion PostgreSQL (vient du Secret `mobility-secrets`) |
| `CASSANDRA_HOSTS` | ETL | Nœuds Cassandra, séparés par des virgules |
| `CASSANDRA_KEYSPACE` | ETL | `mobility` par défaut |
| `CASSANDRA_DC` | ETL | Datacenter (`datacenter1`) |
| `CASSANDRA_RF` | ETL | Facteur de réplication (1 en local, 3 sur Kubernetes) |
| `CASSANDRA_WRITE_CONSISTENCY` | ETL | Niveau d'écriture (`QUORUM`) |
| `API_URL` | Dashboard | Adresse de l'API |
| `CORS_ORIGINS` | API | Origines autorisées |
| `APP_VERSION` | API | Version affichée (mise par Jenkins) |

Le fichier `.env.example` montre les variables pour le lancement local ; le vrai `.env` n'est pas dans Git.

Adresses : dashboard :30501, API :30080, Jenkins :8080, SonarQube :9000, Prometheus :30090,
Grafana :30300 (sur 192.168.252.2).

## Le pipeline Jenkins

Jenkins regarde la branche `dev` toutes les 5 minutes et lance le pipeline s'il y a un nouveau commit :

1. récupération du code et calcul de la version (`1.0.<numéro de build>-<commit>`) ;
2. tests dans un conteneur Python 3.12, le build échoue si la couverture est sous 80 % ;
3. analyse SonarQube puis attente du Quality Gate ;
4. construction des 3 images Docker ;
5. envoi sur Docker Hub (`chaycrypto/mobility-api`, `-etl`, `-dashboard`) ;
6. déploiement sur k3s ;
7. smoke test sur `/api/health` ;
8. si le déploiement ou le smoke test échoue, retour à la version précédente (`rollout undo`).

Résultat actuel : 119 tests, 94 % de couverture, Quality Gate validé.

Les tests couvrent la transformation des données, le chargement PostgreSQL et Cassandra
(avec des fausses connexions), toutes les routes de l'API, les métriques et le dashboard
(avec `streamlit.testing`). Les tests d'intégration avec une vraie base sont ignorés
quand PostgreSQL n'est pas lancé (c'est le cas dans Jenkins).

Images publiées sur Docker Hub (tag `1.0.<build>-<commit>` et `latest`) :
- https://hub.docker.com/r/chaycrypto/mobility-api
- https://hub.docker.com/r/chaycrypto/mobility-etl
- https://hub.docker.com/r/chaycrypto/mobility-dashboard

Rollback : si le déploiement ou le smoke test échoue, le pipeline lance
`kubectl rollout undo` sur l'API et le dashboard. On peut aussi le faire à la main :
```bash
kubectl -n mobility rollout history deployment/api
kubectl -n mobility rollout undo deployment/api
```
Le jeton SonarQube et le jeton Docker Hub sont stockés dans les credentials Jenkins.

## Kubernetes

- PostgreSQL : StatefulSet avec un volume persistant
- Cassandra : StatefulSet de 3 nœuds, un volume par nœud
- API : 2 réplicas, mise à jour sans coupure, sondes liveness/readiness
- Dashboard : Deployment
- ETL : CronJob toutes les 10 minutes (jamais deux en même temps)
- Prometheus et Grafana dans un namespace `monitoring`

## Tests de panne Cassandra

J'ai écrit un script (`scripts/cassandra-failover.sh`) qui casse des nœuds et lit les données
avec les niveaux ONE, QUORUM et ALL. Le résultat complet est dans `docs/tests-cassandra.log`.
Configuration : keyspace `mobility`, stratégie `NetworkTopologyStrategy` avec
`datacenter1: 3`, donc chaque donnée est copiée sur les 3 nœuds (un seul datacenter,
un seul rack, snitch `GossipingPropertyFileSnitch`). Chaque nœud a son propre volume persistant.

Protocole : pour chaque scénario, je lis la table avec `cqlsh` en ONE, QUORUM puis ALL
depuis `cassandra-0`, et je regarde l'état du cluster avec `nodetool status`.

| Scénario | Nœuds en ligne | ONE | QUORUM | ALL |
|---|---|---|---|---|
| Cluster normal | 3/3 | OK | OK | OK |
| Un pod supprimé | 2/3 | OK | OK | échec |
| ETL pendant la panne | 2/3 | | écriture OK | |
| Le pod revient | 3/3 | OK | OK | OK |
| Deux nœuds arrêtés | 1/3 | OK | échec | échec |

Ce que j'en retiens : avec QUORUM, on peut perdre un nœud sans que l'application s'arrête.
Le pod supprimé est recréé automatiquement par le StatefulSet avec ses données.
ALL est trop strict (un seul nœud en panne bloque tout) et ONE peut lire une donnée pas à jour.

## Monitoring

L'API expose ses métriques sur `/metrics` : nombre de requêtes, temps de réponse, et des
indicateurs métier (véhicules par état, batterie moyenne, date de la dernière collecte).
Prometheus récupère aussi la mémoire des pods.

Le dashboard Grafana montre ces indicateurs dans le temps. J'ai aussi mis 4 alertes dans
Prometheus : API indisponible, base injoignable, pas de collecte depuis 30 minutes,
plus de 25 % de véhicules en batterie critique.

## Captures (preuves de fonctionnement)

Les captures sont dans `docs/captures/` :

| Capture | Ce qu'elle montre |
|---|---|
| ![](docs/captures/01-jenkins-pipeline.png) | Pipeline Jenkins complet en succès |
| ![](docs/captures/02-sonarqube.png) | SonarQube : couverture et Quality Gate Passed |
| ![](docs/captures/03-dockerhub.png) | Images publiées sur Docker Hub |
| ![](docs/captures/04-pods.png) | État des pods Kubernetes |
| ![](docs/captures/05-dashboard.png) | Dashboard métier avec la carte |
| ![](docs/captures/06-dashboard-critiques.png) | Filtre batterie < 20 % |
| ![](docs/captures/07-api.png) | Documentation de l'API |
| ![](docs/captures/08-cassandra.png) | Tests de panne Cassandra |
| ![](docs/captures/09-grafana.png) | Dashboard Grafana |
| ![](docs/captures/10-prometheus-alertes.png) | Alertes Prometheus |

## Choix techniques

- VM locale avec Multipass : le prof a demandé un déploiement sur une VM, sans cloud.
- k3s au lieu de Minikube : plus léger dans une VM. Les images passent par Docker Hub.
- Ma VM est en arm64 (Mac M2). L'image Docker du scanner SonarQube n'existe qu'en amd64,
  donc j'utilise la version zip du scanner.
- PostgreSQL pour l'état actuel (requêtes et filtres de l'API), Cassandra pour l'historique
  qui grossit tout le temps et doit résister à une panne.
- Pour mettre à jour l'état actuel, je fais DELETE + INSERT dans une transaction et pas TRUNCATE,
  pour que l'API puisse continuer à lire pendant l'écriture.

## Limites

- Tout est sur une seule VM : si elle s'arrête, tout s'arrête.
- Les alertes ne sont pas envoyées (pas d'Alertmanager).
- La VM a 8 Go de mémoire pour tout (Kubernetes, Cassandra x3, Jenkins, SonarQube), c'est juste.
- Le flux Dott ne donne que les véhicules disponibles, donc certains indicateurs restent à 0.

## Utilisation de l'IA

J'ai utilisé un assistant IA (Claude) tout au long du projet. Il a proposé une grande partie
du code (ETL, API, dashboard, tests), les Dockerfiles, le Jenkinsfile, les manifests Kubernetes,
le script de tests de panne, la configuration du monitoring et une première version de ce README.
Il m'a aussi aidée à comprendre les erreurs et à les corriger.

De mon côté, j'ai installé et configuré l'environnement (VM, k3s, Jenkins, SonarQube, Docker Hub,
secrets), lancé les tests et le pipeline, vérifié les résultats à chaque étape et fait remonter
les erreurs rencontrées, par exemple :
- un test d'intégration qui vidait la vraie table PostgreSQL (corrigé avec une transaction annulée) ;
- l'image du scanner SonarQube incompatible avec ma VM arm64 (remplacée par la version zip) ;
- un premier test de panne Cassandra qui lisait trop tôt, avant que le nœud soit vu en panne
  (le script attend maintenant que le nœud soit marqué « DN »).
