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
            steps {
                withSonarQubeEnv('sonarqube') {
                    sh '''
                        docker run --rm --network host --volumes-from jenkins -w "$WORKSPACE" \
                            -e SONAR_HOST_URL="$SONAR_HOST_URL" -e SONAR_TOKEN="$SONAR_AUTH_TOKEN" \
                            sonarsource/sonar-scanner-cli \
                            -Dsonar.projectBaseDir="$WORKSPACE" \
                            -Dsonar.projectVersion="$IMAGE_TAG"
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
