#!/usr/bin/env python3
"""Регистрация шаблона при остановленном сервере."""
import argparse
from utils.face.recognition import create_embeddings_from_camera, register_active_embedding, active_embedding_backend


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--name')
    group.add_argument('--user-id', type=int)
    args = parser.parse_args()
    if args.user_id is not None and (args.user_id <= 0 or active_embedding_backend() != 'sface'):
        parser.error('--user-id доступен только для SFace')
    if args.name is not None and (not args.name.strip() or len(args.name.strip()) > 255):
        parser.error('Некорректное имя')
    print(f'Модель: {active_embedding_backend()}')
    input('Встаньте перед камерой и нажмите Enter.')
    embeddings = create_embeddings_from_camera()
    if embeddings is None or len(embeddings) != 1:
        parser.exit(1, 'Требуется ровно одно лицо\n')
    register_active_embedding(embeddings[0], username=args.name, user_id=args.user_id)
    print('Шаблон зарегистрирован')


if __name__ == '__main__':
    main()
