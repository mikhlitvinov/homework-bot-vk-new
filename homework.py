import logging
import os
import random
import sys
import time
from http import HTTPStatus

import requests
import vk_api
from dotenv import load_dotenv


load_dotenv()

PRACTICUM_TOKEN = os.getenv('PRACTICUM_TOKEN')
VK_TOKEN = os.getenv('VK_TOKEN')
VK_USER_ID = os.getenv('VK_USER_ID')

RETRY_PERIOD = 600
RETRY_PERIOD_IN_SECONDS = RETRY_PERIOD
ENDPOINT = 'https://practicum.yandex.ru/api/user_api/homework_statuses/'
HEADERS = {'Authorization': f'OAuth {PRACTICUM_TOKEN}'}


HOMEWORK_VERDICTS = {
    'approved': 'Работа проверена: ревьюеру всё понравилось. Ура!',
    'reviewing': 'Работа взята на проверку ревьюером.',
    'rejected': 'Работа проверена: у ревьюера есть замечания.'
}

logger = logging.getLogger(__name__)


def check_tokens():
    """Проверяет, все ли нужные переменные заданы."""
    # Собираем названия переменных и их значения.
    tokens = {
        'PRACTICUM_TOKEN': PRACTICUM_TOKEN,
        'VK_TOKEN': VK_TOKEN,
        'VK_USER_ID': VK_USER_ID,
    }
    all_tokens_present = True

    for env_name, env_value in tokens.items():
        # Если значение пустое, записываем ошибку в лог.
        if not env_value:
            logger.critical(
                'Не задана переменная: %s',
                env_name,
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
        # Записываем ошибку вместе со стеком вызовов.
        logger.exception('Не удалось отправить сообщение в VK: %s', error)
        return False

    logger.debug('Бот отправил сообщение: %s', message)
    return True


def get_api_answer(timestamp):
    """Получает данные о статусах домашних работ."""
    request_params = {'from_date': timestamp}

    try:
        response = requests.get(
            ENDPOINT,
            headers=HEADERS,
            params=request_params,
            timeout=10,
        )
    except requests.RequestException as error:
        # Добавляем сведения о неудачном запросе.
        raise RuntimeError(
            f'Не удалось обратиться к API Практикума. '
            f'Адрес: {ENDPOINT}. Параметры: {request_params}. '
            f'Ошибка: {error}'
        ) from error

    # Проверяем код ответа сервера.
    if response.status_code != HTTPStatus.OK:
        raise RuntimeError(
            f'Ошибка ответа API Практикума. '
            f'Адрес: {ENDPOINT}. Параметры: {request_params}. '
            f'Код ответа: {response.status_code}. '
            f'Тело ответа: {response.text}'
        )

    return response.json()


def check_response(response):
    """Проверяет ответ API и возвращает список домашних работ."""
    if not isinstance(response, dict):
        raise TypeError(
            'Ответ API должен быть словарём, '
            f'получен {type(response).__name__}.'
        )

    # Проверяем, есть ли нужные ключи.
    for key in ('homeworks', 'current_date'):
        if key not in response:
            raise KeyError(f'В ответе API нет ключа "{key}".')

    homeworks = response['homeworks']
    current_date = response['current_date']

    # Домашние работы должны находиться в списке.
    if not isinstance(homeworks, list):
        raise TypeError(
            'Значение homeworks должно быть списком, '
            f'получен {type(homeworks).__name__}.'
        )

    # Временная метка должна быть целым числом.
    if not isinstance(current_date, int):
        raise TypeError(
            'Значение current_date должно быть целым числом, '
            f'получен {type(current_date).__name__}.'
        )

    return homeworks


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
        format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
        handlers=(logging.StreamHandler(sys.stdout),),
    )

    if not check_tokens():
        sys.exit(1)

    vk_session = vk_api.VkApi(token=VK_TOKEN)
    vk = vk_session.get_api()

    timestamp = int(time.time())
    last_messages = {}
    last_error = None

    while True:
        try:
            response_content = get_api_answer(timestamp)
            homeworks = check_response(response_content)

            logger.debug(
                'Домашних работ в ответе API: %s.', len(homeworks),
            )

            all_messages_sent = True

            for homework in homeworks:
                message = parse_status(homework)
                homework_name = homework['homework_name']

                if message == last_messages.get(homework_name):
                    logger.debug(
                        'Статус работы "%s" не изменился.', homework_name,
                    )
                    continue

                if not send_message(vk, message):
                    all_messages_sent = False
                    break

                last_messages[homework_name] = message

            # При неудачной отправке повторим попытку позже.
            if not all_messages_sent:
                continue

            # Весь список обработан — запоминаем время ответа.
            timestamp = response_content['current_date']
            last_error = None

        except Exception as error:
            message = f'Сбой в работе программы: {error}'
            logger.exception(message)

            if message != last_error and send_message(vk, message):
                last_error = message

        finally:
            # Пауза выполняется и после continue, и после ошибки.
            time.sleep(RETRY_PERIOD_IN_SECONDS)


if __name__ == '__main__':
    main()
