FROM node:20.19.5-alpine AS dev

WORKDIR /app/frontend

ENV NODE_ENV=development

COPY package*.json ./

RUN npm install --legacy-peer-deps

COPY . .

EXPOSE 3000

CMD ["npm", "start"]