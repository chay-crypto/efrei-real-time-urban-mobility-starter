// Pipeline CI/CD - Urban Mobility
// Jenkins tourne dans la VM (réseau host) : SonarQube = localhost:9000, k3s = 127.0.0.1:6443.
// Les étapes Python tournent dans un conteneur python:3.12-slim (version demandée),
// qui partage le workspace de Jenkins grâce à --volumes-from jenkins.

pipeline {
    agent any

    options {
        timestamps()
        disableConcurrentBuilds()
        buildDiscarder(logRotator(numToKeepStr: '15'))
    }

    environment {
        DOCKERHUB_USER = 'chaycrypto'
        K8S_NAMESPACE  = 'mobility'
        API_SMOKE_URL  = 'http://localhost:30080/api/health'
    }

    stages {
        stage('Checkout') {
            steps {
                checkout scm
                script {
                    env.SHORT_SHA = sh(script: 'git rev-parse --short HEAD', returnStdout: true).trim()
                    env.IMAGE_TAG = "1.0.${env.BUILD_NUMBER}-${env.SHORT_SHA}"
                }
                echo "Version construite : ${env.IMAGE_TAG}"
            }
        }

        stage('Tests + couverture') {
            steps {
                sh '''
                    docker run --rm --volumes-from jenkins -w "$WORKSPACE" \
                        --user "$(id -u):$(id -g)" -e HOME=/tmp \
                        -e CASS_DRIVER_NO_EXTENSIONS=1 -e CASS_DRIVER_NO_CYTHON=1 \
                        python:3.12-slim sh -c '
                            python -m venv /tmp/venv &&
                            /tmp/venv/bin/pip install -q -r requirements.txt &&
                            /tmp/venv/bin/python -m pytest \
                                --cov=data_pipeline --cov=backend --cov=frontend \
                                --cov-report=xml:coverage.xml --cov-report=term \
                                --cov-fail-under=80 \
                                --junitxml=reports/junit.xml
                        '
                '''
            }
            post {
                always { junit allowEmptyResults: true, testResults: 'reports/junit.xml' }
            }
        }

        stage('Analyse SonarQube') {
            // L'image Docker officielle du scanner n'existe qu'en amd64 (la VM est en arm64) :
            // on utilise donc le scanner "zip", qui tourne avec le Java déjà présent dans Jenkins.
            // Il est téléchargé une seule fois puis gardé dans $JENKINS_HOME/tools.
            environment {
                SCANNER_VERSION = '6.2.1.4610'
            }
            steps {
                withSonarQubeEnv('sonarqube') {
                    sh '''
                        SCANNER_DIR="$JENKINS_HOME/tools/sonar-scanner-$SCANNER_VERSION"
                        if [ ! -x "$SCANNER_DIR/bin/sonar-scanner" ]; then
                            mkdir -p "$JENKINS_HOME/tools"
                            curl -fsSLo /tmp/sonar-scanner.zip \
                                "https://binaries.sonarsource.com/Distribution/sonar-scanner-cli/sonar-scanner-cli-$SCANNER_VERSION.zip"
                            python3 -m zipfile -e /tmp/sonar-scanner.zip "$JENKINS_HOME/tools/"
                            chmod +x "$SCANNER_DIR"/bin/* "$SCANNER_DIR"/jre/bin/* 2>/dev/null || true
                            rm -f /tmp/sonar-scanner.zip
                        fi
                        "$SCANNER_DIR/bin/sonar-scanner" \
                            -Dsonar.host.url="$SONAR_HOST_URL" \
                            -Dsonar.token="$SONAR_AUTH_TOKEN" \
                            -Dsonar.projectVersion="$IMAGE_TAG" \
                            -Dsonar.scanner.skipJreProvisioning=true
                    '''
                }
            }
        }

        stage('Quality Gate') {
            steps {
                timeout(time: 5, unit: 'MINUTES') {
                    waitForQualityGate abortPipeline: true
                }
            }
        }

        stage('Build images') {
            steps {
                sh '''
                    for svc in api etl dashboard; do
                        docker build -f docker/$svc.Dockerfile \
                            -t $DOCKERHUB_USER/mobility-$svc:$IMAGE_TAG \
                            -t $DOCKERHUB_USER/mobility-$svc:latest .
                    done
                '''
            }
        }

        stage('Push Docker Hub') {
            steps {
                withCredentials([usernamePassword(credentialsId: 'dockerhub',
                                                  usernameVariable: 'DH_USER',
                                                  passwordVariable: 'DH_TOKEN')]) {
                    sh '''
                        echo "$DH_TOKEN" | docker login -u "$DH_USER" --password-stdin
                        for svc in api etl dashboard; do
                            docker push $DOCKERHUB_USER/mobility-$svc:$IMAGE_TAG
                            docker push $DOCKERHUB_USER/mobility-$svc:latest
                        done
                    '''
                }
            }
            post {
                always { sh 'docker logout || true' }
            }
        }

        stage('Déploiement k3s') {
            steps {
                script { env.DEPLOY_STARTED = 'true' }
                sh '''
                    kubectl apply -f k8s/00-namespace.yaml
                    kubectl -n $K8S_NAMESPACE create configmap db-schema \
                        --from-file=01-schema.sql=database/schema.sql \
                        --dry-run=client -o yaml | kubectl apply -f -
                    kubectl apply -f k8s/
                    kubectl -n $K8S_NAMESPACE set image deployment/api api=$DOCKERHUB_USER/mobility-api:$IMAGE_TAG
                    kubectl -n $K8S_NAMESPACE set image deployment/dashboard dashboard=$DOCKERHUB_USER/mobility-dashboard:$IMAGE_TAG
                    kubectl -n $K8S_NAMESPACE set image cronjob/etl etl=$DOCKERHUB_USER/mobility-etl:$IMAGE_TAG
                    kubectl -n $K8S_NAMESPACE set env deployment/api APP_VERSION=$IMAGE_TAG
                    kubectl -n $K8S_NAMESPACE rollout status deployment/api --timeout=180s
                    kubectl -n $K8S_NAMESPACE rollout status deployment/dashboard --timeout=180s
                '''
            }
        }

        stage('Smoke test') {
            steps {
                retry(5) {
                    sleep(time: 5, unit: 'SECONDS')
                    sh 'curl -fsS "$API_SMOKE_URL"'
                }
            }
        }
    }

    post {
        failure {
            script {
                // Si le déploiement ou le smoke test échoue, on revient à la version précédente
                if (env.DEPLOY_STARTED == 'true') {
                    sh '''
                        kubectl -n $K8S_NAMESPACE rollout undo deployment/api || true
                        kubectl -n $K8S_NAMESPACE rollout undo deployment/dashboard || true
                    '''
                }
            }
        }
        always {
            sh 'docker image prune -f || true'
        }
    }
}
