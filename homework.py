import logging
import os
import random
import sys
import time

import requests
import vk_api
from dotenv import load_dotenv


load_dotenv()

PRACTICUM_TOKEN = os.getenv('PRACTICUM_TOKEN')
VK_TOKEN = os.getenv('VK_TOKEN')
VK_USER_ID = os.getenv('VK_USER_ID')

RETRY_PERIOD = 600
ENDPOINT = 'https://practicum.yandex.ru/api/user_api/homework_statuses/'
HEADERS = {'Authorization': f'OAuth {PRACTICUM_TOKEN}'}


HOMEWORK_VERDICTS = {
    'approved': 'Работа проверена: ревьюеру всё понравилось. Ура!',
    'reviewing': 'Работа взята на проверку ревьюером.',
    'rejected': 'Работа проверена: у ревьюера есть замечания.'
}


def check_tokens():
    """Проверяет, все ли нужные переменные заданы."""
    # Собираем названия переменных и их значения.
    tokens = {
        'PRACTICUM_TOKEN': PRACTICUM_TOKEN,
        'VK_TOKEN': VK_TOKEN,
        'VK_USER_ID': VK_USER_ID,
    }
    all_tokens_present = True

    for name, value in tokens.items():
        # Если значение пустое, записываем ошибку в лог.
        if not value:
            logging.critical(
                'Не задана переменная: %s',
                name,
            )
            all_tokens_present = False

    # True — всё есть, False — чего-то не хватает.
    return all_tokens_present


def send_message(vk, message):
    """Отправляет сообщение пользователю в VK."""
    try:
        vk.messages.send(
            user_id=VK_USER_ID,
            message=message,
            random_id=random.randint(1, 100000),
        )
    except (vk_api.exceptions.ApiError, requests.RequestException) as error:
        # Если отправить не получилось, записываем ошибку.
        logging.error('Не удалось отправить сообщение в VK: %s', error)
        return False

    # Если отправка прошла успешно, записываем это в лог.
    logging.debug('Бот отправил сообщение: %s', message)
    return True


def get_api_answer(timestamp):
    """Получает данные о статусах домашних работ."""
    try:
        response = requests.get(
            ENDPOINT,
            headers=HEADERS,
            params={'from_date': timestamp},
            timeout=10,
        )
    except requests.RequestException as error:
        # Добавляем понятное описание сетевой ошибки.
        raise RuntimeError(
            f'Не удалось обратиться к API Практикума: {error}'
        ) from error

    # Ожидаем от API именно код 200.
    if response.status_code != 200:
        raise RuntimeError(
            f'Эндпоинт {ENDPOINT} вернул код {response.status_code}.'
        )

    return response.json()


def check_response(response):
    """Проверяет ответ API и возвращает список домашних работ."""
    if not isinstance(response, dict):
        raise TypeError('Ответ API должен быть словарём.')

    # Проверяем, есть ли нужные ключи.
    for key in ('homeworks', 'current_date'):
        if key not in response:
            raise KeyError(f'В ответе API нет ключа "{key}".')

    # Домашние работы должны находиться в списке.
    if not isinstance(response['homeworks'], list):
        raise TypeError('Значение homeworks должно быть списком.')

    # Временная метка должна быть целым числом.
    if not isinstance(response['current_date'], int):
        raise TypeError('Значение current_date должно быть целым числом.')

    return response['homeworks']


def parse_status(homework):
    """Готовит сообщение о статусе домашней работы."""
    if not isinstance(homework, dict):
        raise TypeError('Данные домашней работы должны быть словарём.')

    # Проверяем наличие названия работы и её статуса.
    for key in ('homework_name', 'status'):
        if key not in homework:
            raise KeyError(f'В данных домашней работы нет ключа "{key}".')

    homework_name = homework['homework_name']
    status = homework['status']

    # Проверяем, известен ли нам такой статус.
    if status not in HOMEWORK_VERDICTS:
        raise ValueError(f'Неизвестный статус домашней работы: {status}')

    verdict = HOMEWORK_VERDICTS[status]

    return f'Изменился статус проверки работы "{homework_name}". {verdict}'


def main():
    """Запускает бота и проверяет статусы домашних работ."""
    logging.basicConfig(
        level=logging.DEBUG,
        format='%(asctime)s [%(levelname)s] %(message)s',
        handlers=[logging.StreamHandler(sys.stdout)],
    )

    # Если нужных переменных нет, останавливаем программу.
    if not check_tokens():
        sys.exit(1)

    # Подключаемся к VK.
    vk_session = vk_api.VkApi(token=VK_TOKEN)
    vk = vk_session.get_api()

    timestamp = int(time.time())
    last_messages = {}
    last_error = None

    while True:
        try:
            response = get_api_answer(timestamp)
            homeworks = check_response(response)

            if not homeworks:
                logging.debug('Новых статусов домашних работ нет.')

            # Проверяем каждую работу из ответа.
            for homework in homeworks:
                message = parse_status(homework)
                homework_name = homework['homework_name']

                if message == last_messages.get(homework_name):
                    logging.debug(
                        'Статус работы "%s" не изменился.', homework_name,
                    )
                    continue

                if not send_message(vk, message):
                    # Прерываем отправку и повторим попытку позже.
                    break

                last_messages[homework_name] = message
            else:
                # Сдвигаем время, когда весь список обработан.
                timestamp = response['current_date']
                last_error = None

        except Exception as error:
            message = f'Сбой в работе программы: {error}'
            logging.error(message)

            # Повторяющуюся ошибку отправляем только один раз.
            if message != last_error and send_message(vk, message):
                last_error = message

        finally:
            # Ждём десять минут, даже если произошла ошибка.
            time.sleep(RETRY_PERIOD)


if __name__ == '__main__':
    main()
