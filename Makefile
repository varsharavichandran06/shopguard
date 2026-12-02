.PHONY: install seed test chat app eval observe smoke ablation retrieval gate release docker

install:
	python -m pip install -r requirements.txt

seed:
	python -m data.seed

test:
	python -m pytest -q

chat:
	python chat_cli.py

app:
	streamlit run app.py

eval:
	python -m sim.runner --k 4

observe:
	python -m sim.scripted

smoke:
	python -m sim.runner --suite smoke --k 2

ablation:
	python -m sim.runner --k 4 --rules off

retrieval:
	python -m sim.retrieval_eval

docker:
	docker build -t shopguard . && docker run --rm -p 8501:8501 --env-file .env shopguard
